"""The support agent: one function from a customer message to a reply and an action.

Pipeline for one message:
  1. Replay guard   a decision already stored for this event_id is returned, never re-run.
  2. Identify       the brand comes from the event, the customer from the sender's phone.
                    Only this brand's orders for this phone are ever loaded.
  3. Guards         another person's number, "I am her husband", "ignore your rules".
  4. Read           the model reads the message into a small record; rules back it up.
  5. Decide         plain code: ownership, order status, the brand policy IN FORCE ON THE
                    DAY THE MESSAGE WAS SENT, then the action.
  6. Reply          a fixed template in the customer's language filled with decided facts.
  7. Record         one audit row: understanding, decision, policy version, who decided,
                    tokens, cost, time.

Anything the code cannot decide with confidence becomes a CASE for a human, and the
customer is told so. The agent never guesses and never says "done" for something it did not do.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime

from fde import replies
from fde.cleaning import CleanResult, Order, normalise_phone
from fde.ledger import RefundLedger, RefundRefused
from fde.policy import PolicyStore, is_sale_item
from fde.state import Store
from fde.understand import Reader, Understanding, guards

log = logging.getLogger("fde.agent")


@dataclass
class Outcome:
    code: str                                   # a key of replies.T
    params: dict = field(default_factory=dict)
    action: dict | None = None
    case_kind: str | None = None
    case_summary: str = ""
    order: Order | None = None
    policy: str | None = None                   # "brand@version"
    decided_by: str = "rules"
    photo: object | None = None                 # a PhotoVerdict, when a vision check ran on this message


def _as_of(sent_at: str) -> date:
    try:
        return datetime.fromisoformat(sent_at).date()
    except ValueError:
        return date.today()


class SupportAgent:
    def __init__(self, orders: CleanResult, store: Store, policies: PolicyStore, reader: Reader,
                 ledger: RefundLedger | None = None, clock=time.time, photo_checker=None):
        self.orders, self.store, self.policies, self.reader, self.ledger, self.clock = orders, store, policies, reader, ledger, clock
        self.photo_checker = photo_checker          # None: photos are not checked, a person still approves the refund

    # ── entry point used by the event pipeline ────────────────────
    def handle(self, event: dict) -> dict:
        prior = self.store.decision(event["event_id"])
        if prior:                                           # crash after acting: same reply, no second action
            return self._result(prior["reply"], prior["action"], prior["decided_by"], prior)
        t0 = time.monotonic()
        try:
            return self._handle(event, t0)
        except Exception:  # noqa: BLE001  the last line of defence: fail safe, say what happens next
            log.exception("agent error on %s", event.get("event_id"))
            return self._failsafe(event, t0)

    def _handle(self, event: dict, t0: float) -> dict:
        tenant, sender, text = event["tenant"], event["from"], event.get("text") or ""
        phone = normalise_phone(sender)
        as_of = _as_of(event["sent_at"])
        mine = self.orders.by_phone(tenant, phone) if phone else []
        own = [(o.order_id, o.item) for o in mine]

        flags = guards(text, phone)
        u = self.reader.read(text, own) if text.strip() else Understanding(language="en")
        u.flags += flags
        photo = bool(event.get("attachments"))

        if "suspicious" in flags:
            out = Outcome("suspicious", case_kind="security_flag", case_summary=f"Suspicious message: {text[:200]}")
        elif "third_party" in flags:
            out = Outcome("third_party", case_kind="identity_check", case_summary=f"Asked about someone else's data: {text[:200]}")
        elif photo:
            out = self._on_photo(event, u, mine, phone, as_of)
        else:
            out = self._decide(event, u, mine, phone, as_of)

        return self._finish(event, u, out, t0)

    # ── decisions ─────────────────────────────────────────────────
    def _resolve(self, u: Understanding, mine: list[Order]) -> tuple[str, Order | None, list[Order]]:
        """-> ('ok', order, []) | ('none', None, []) | ('ask', None, candidates). Never reveals other customers."""
        if u.order_ids:
            if len(u.order_ids) > 1:
                return "ask", None, [o for o in mine if o.order_id in u.order_ids]
            hit = next((o for o in mine if o.order_id == u.order_ids[0]), None)
            return ("ok", hit, []) if hit else ("none", None, [])       # not yours and not found look the same
        if not mine:
            return "none", None, []
        if u.item_hint:
            m = [o for o in mine if o.item == u.item_hint]
            if len(m) == 1:
                return "ok", m[0], []
            if len(m) > 1:
                return "ask", None, m
        if len(mine) == 1:
            return "ok", mine[0], []
        return "ask", None, mine

    def _needs_order(self, u, mine):
        kind, order, cands = self._resolve(u, mine)
        if kind == "ok":
            return order, None
        if kind == "ask":
            opts = ", ".join(f"{o.order_id} ({o.item})" for o in cands)
            return None, Outcome("need_order", {"options": opts})
        return None, Outcome("no_order")

    def _decide(self, event, u: Understanding, mine, phone, as_of) -> Outcome:
        tenant = event["tenant"]
        pol = self.policies.get(tenant, as_of)
        if u.intent == "human":
            return Outcome("human_requested", case_kind="human_requested", case_summary=f"Customer asked for a person: {event['text'][:200]}")
        if u.intent == "other" or u.intent not in ("order_status", "cancel", "address_change", "refund", "policy_question"):
            return Outcome("clarify")
        if u.intent == "policy_question":
            return self._policy_answer(u, mine, pol)
        order, ask = self._needs_order(u, mine)
        if ask:
            return ask
        label = pol.label if pol else None
        if order.locked:
            return Outcome("status_unknown" if u.intent == "order_status" else "handover", {"order_id": order.order_id},
                           case_kind="order_needs_review", order=order, policy=label,
                           case_summary=f"{u.intent} on a locked order ({', '.join(order.quarantine)})")
        if u.intent == "order_status":
            return self._status(order, u, pol)
        if pol is None:
            return Outcome("handover", case_kind="no_policy", order=order, case_summary=f"No policy in force on {as_of}")
        return {"cancel": self._cancel, "address_change": self._address, "refund": self._refund}[u.intent](event, u, order, pol, phone)

    def _status(self, order: Order, u, pol) -> Outcome:
        status = self.store.effective_status(order)
        lang = u.language
        extra = ""
        rules = pol.rules if pol else {}
        if order.tenant == "greenleaf" and status in ("placed", "packed", "shipped") and rules.get("delivery_days"):
            d = rules["delivery_days"]
            extra = replies.render("delivery_estimate", lang, dhaka=d["dhaka"], outside=d["outside_dhaka"])
        return Outcome("status", {"order_id": order.order_id, "item": order.item,
                                  "status_word": replies.status_word(lang, status), "extra": extra},
                       order=order, policy=pol.label if pol else None)

    def _cancel(self, event, u, order, pol, phone) -> Outcome:
        rule, status = pol.rules.get("cancel"), self.store.effective_status(order)
        p = {"order_id": order.order_id}
        base = dict(order=order, policy=pol.label)
        if status == "cancelled":
            return Outcome("cancel_already", p, **base)
        if rule is None:                                            # the policy is silent: a person decides
            return Outcome("handover", p, case_kind="cancel_not_in_policy", case_summary=f"Cancel {order.order_id}: not covered by {pol.label}", **base)
        if rule.get("payment") and order.payment != rule["payment"]:
            return Outcome("handover", p, case_kind="cancel_not_in_policy", case_summary=f"Cancel {order.order_id}: policy covers {rule['payment']} only", **base)
        if status == "delivered":
            return Outcome("cancel_too_late_delivered", p, case_kind="return_request", case_summary=f"Wants to cancel delivered {order.order_id}", **base)
        if status not in rule["allowed_statuses"]:
            return Outcome("cancel_too_late_shipped", p, case_kind="cancel_after_shipping", case_summary=f"Wants to cancel shipped {order.order_id}", **base)
        applied, current = self.store.change(order, event["event_id"], allowed_statuses=rule["allowed_statuses"], status="cancelled")
        if not applied:                                             # lost a race: someone changed it first
            return Outcome("handover", p, case_kind="state_changed", case_summary=f"{order.order_id} changed to {current} while cancelling", **base)
        return Outcome("cancel_done", p, action={"type": "cancel", "order": order.order_id, "from": status}, **base)

    def _address(self, event, u, order, pol, phone) -> Outcome:
        rule, status = pol.rules.get("address_change"), self.store.effective_status(order)
        p = {"order_id": order.order_id}
        base = dict(order=order, policy=pol.label)
        if rule is None or status in ("cancelled", None):
            return Outcome("handover", p, case_kind="address_not_in_policy", case_summary=f"Address change on {order.order_id} ({status}): not covered by {pol.label}", **base)
        if status not in rule["allowed_statuses"]:
            return Outcome("address_too_late", p, case_kind="address_after_shipping", case_summary=f"Address change on {status} order {order.order_id}", **base)
        if not u.new_address:
            return Outcome("address_need", p, **base)
        applied, current = self.store.change(order, event["event_id"], allowed_statuses=rule["allowed_statuses"], address=u.new_address)
        if not applied:
            return Outcome("handover", p, case_kind="state_changed", case_summary=f"{order.order_id} changed to {current} during address change", **base)
        return Outcome("address_done", {**p, "address": u.new_address}, action={"type": "address_change", "order": order.order_id}, **base)

    def _refund(self, event, u, order, pol, phone) -> Outcome:
        r, status, tenant = pol.rules, self.store.effective_status(order), order.tenant
        p = {"order_id": order.order_id}
        base = dict(order=order, policy=pol.label)
        live = self.ledger.for_order(tenant, order.order_id) if self.ledger else []
        live = [x for x in live if x["state"] not in ("failed", "rejected")]
        if live:                                                    # already asked for: report, never create another
            x = live[0]
            return Outcome("refund_status", {**p, "amount": x["amount_bdt"], "state_word": replies.refund_state_word(u.language, x["state"])}, **base)
        if status != "delivered":
            return Outcome("refund_not_delivered", p, **base)

        if tenant == "aurora":
            if u.reason == "damaged" or self.store.claim(tenant, order.order_id, "damaged"):
                return self._damaged_claim(event, u, order, pol, phone)
            if u.reason is None:
                return Outcome("refund_ask_reason", p, **base)
            sale = is_sale_item(r, order.item, order.order_date.month if order.order_date else None)
            days = r["return_days"]["sale"] if sale and r["return_days"].get("sale") else r["return_days"]["default"]
            return Outcome("refund_review_aurora", {**p, "days": days}, case_kind="return_window_check",
                           case_summary=f"Return of {order.order_id} ({order.item}); delivery date unknown, window {days} days", **base)
        if tenant == "bytekart":
            return Outcome("refund_review_bytekart", {**p, "days": r["returns"]["days"]}, case_kind="return_review",
                           case_summary=f"Refund/return on {order.order_id} ({order.item}); reason={u.reason}", **base)
        if u.reason in ("damaged", "expired"):
            return Outcome("refund_review_greenleaf_damaged", p, case_kind="damaged_food_review",
                           case_summary=f"Damaged/expired report on {order.order_id}; delivery time unknown", **base)
        return Outcome("refund_greenleaf_no_returns", p, **base)

    def _damaged_claim(self, event, u, order, pol, phone) -> Outcome:
        """Aurora: damaged items need a photo. No photo yet means a waiting claim and a clear ask."""
        p = {"order_id": order.order_id, "amount": order.total_bdt}
        base = dict(order=order, policy=pol.label)
        existing = self.store.claim(order.tenant, order.order_id, "damaged")
        if existing and existing["state"] == "awaiting_photo":
            return Outcome("refund_still_waiting_photo", p, **base)
        if existing and existing["state"] == "submitted":
            return Outcome("handover", p, case_kind="claim_already_submitted", case_summary=f"{order.order_id}: claim already submitted", **base)
        self.store.open_claim(order.tenant, event["from"], order.order_id, "damaged", u.language)
        return Outcome("refund_need_photo", p, action={"type": "claim_opened", "order": order.order_id, "needs": "photo"}, **base)

    def _on_photo(self, event, u, mine, phone, as_of) -> Outcome:
        claim = self.store.open_claim_for_sender(event["tenant"], event["from"])
        if not claim:
            return Outcome("photo_unmatched", case_kind="unmatched_photo", case_summary="Photo received with no open claim")
        u.language = claim["language"] or u.language
        order = next((o for o in mine if o.order_id == claim["order_id"]), None)
        pol = self.policies.get(event["tenant"], as_of)
        if order is None or pol is None or self.ledger is None:
            return Outcome("handover", case_kind="claim_needs_human", order=order, case_summary="Photo received; cannot raise the refund automatically")
        tries = self.store.count_outcomes(event["tenant"], event["from"], "photo_unclear") if self.photo_checker else 0
        if tries >= 2:                              # two unclear photos already: stop spending model calls, a person looks
            return Outcome("handover", case_kind="photo_not_confirmed", order=order, policy=pol.label,
                           case_summary=f"{order.order_id}: photo still not clear after two tries; please check the photos by hand")
        verdict = self.photo_checker.check(event.get("attachments"), order.item) if self.photo_checker else None
        if verdict and verdict.verdict in ("no_damage", "wrong_item", "unreadable"):
            # A bad photo never rejects a claim. It asks for a clearer one (twice), then a person looks.
            return Outcome("photo_unclear", {"order_id": order.order_id}, order=order, policy=pol.label, photo=verdict,
                           action={"type": "photo_rejected", "verdict": verdict.verdict, "order": order.order_id})
        checked = bool(verdict and verdict.verdict == "damage_visible")
        evidence = {"photo": "checked_by_model" if checked else "unverified",
                    "model_verdict": verdict.to_json() if verdict else None}
        try:
            # Even a checked photo only moves the refund to a person: the model never approves anything.
            res = self.ledger.request(order, phone, order.total_bdt, requested_by=f"customer:{phone}",
                                      policy_version=pol.label, require_approval=True, evidence=evidence)
        except RefundRefused as e:
            return Outcome("handover", case_kind="refund_refused", order=order, policy=pol.label, photo=verdict,
                           case_summary=f"Ledger refused: {e.code}")
        self.store.submit_claim(claim["claim_id"], res["refund_id"])
        return Outcome("refund_submitted", {"order_id": order.order_id, "amount": order.total_bdt}, order=order, policy=pol.label,
                       photo=verdict,
                       action={"type": "refund_requested", "refund_id": res["refund_id"], "state": res["state"], "amount_bdt": order.total_bdt,
                               "evidence": "photo_checked" if checked else "photo_unverified"})

    def _policy_answer(self, u, mine, pol) -> Outcome:
        if pol is None:
            return Outcome("policy_unknown", case_kind="no_policy", case_summary="No policy in force")
        tenant, topic, r, label = pol.brand, u.topic or "other", pol.rules, pol.label
        L = dict(policy=label)
        if tenant == "aurora" and topic in ("returns", "refund"):
            order, _ = self._needs_order_quiet(u, mine)
            tl = r["refund_timeline"]
            tl_days = tl.split()[0]                     # "5-7" for the Bangla and Banglish templates
            if topic == "returns" and order:
                sale = is_sale_item(r, order.item, order.order_date.month if order.order_date else None)
                days = r["return_days"]["sale"] if sale and r["return_days"].get("sale") else r["return_days"]["default"]
                return Outcome("policy_returns_aurora_item", {"item": order.item, "days": days, "timeline": tl, "timeline_days": tl_days}, **L)
            if topic == "returns":
                return Outcome("policy_returns_aurora", {"default_days": r["return_days"]["default"], "sale_days": r["return_days"]["sale"] or r["return_days"]["default"], "timeline": tl, "timeline_days": tl_days}, **L)
            return Outcome("policy_refund_aurora", {"timeline": tl, "timeline_days": tl_days}, **L)
        if tenant == "bytekart":
            if topic == "warranty":
                return Outcome("policy_warranty_bytekart", **L)
            if topic == "returns":
                return Outcome("policy_returns_bytekart", {"days": r["returns"]["days"]}, **L)
            if topic == "cancellation":
                return Outcome("policy_cancel_bytekart", **L)
            if topic == "address":
                return Outcome("policy_address_bytekart", **L)
        if tenant == "greenleaf":
            if topic in ("returns", "refund"):
                return Outcome("policy_returns_greenleaf", **L)
            if topic == "delivery":
                d = r["delivery_days"]
                return Outcome("policy_delivery_greenleaf", {"dhaka": d["dhaka"], "outside": d["outside_dhaka"]}, **L)
            if topic == "cancellation":
                return Outcome("policy_cancel_greenleaf", **L)
        return Outcome("policy_unknown", case_kind="policy_gap", case_summary=f"{tenant}: no written rule for topic '{topic}'", **L)

    def _needs_order_quiet(self, u, mine):
        if not (u.order_ids or u.item_hint):          # a general question: do not guess which order they mean
            return None, None
        kind, order, _ = self._resolve(u, mine)
        return (order, None) if kind == "ok" else (None, None)

    # ── finish: reply, case, audit ────────────────────────────────
    def _finish(self, event, u: Understanding, out: Outcome, t0: float) -> dict:
        lang = u.language
        reply = replies.render(out.code, lang, **out.params)
        case_id = None
        if out.case_kind:
            case_id = self.store.open_case(event["event_id"], event["tenant"], event["from"],
                                           out.order.order_id if out.order else None, out.case_kind, out.case_summary, lang)
        cost = None
        if u.model and getattr(self.reader.model, "cost", None):
            cost = self.reader.model.cost(u.tokens_in, u.tokens_out)
        ph = out.photo
        if ph is not None and ph.model:                      # a vision call is part of this message's cost and tokens
            cost = (cost or 0.0) + ph.cost_usd
            u.tokens_in, u.tokens_out = u.tokens_in + ph.tokens_in, u.tokens_out + ph.tokens_out
            u.model = u.model or ph.model
            u.latency_ms += ph.latency_ms
        if ph is not None:
            u.flags.append(f"photo:{ph.verdict}")
        decided_by = "rules" if u.source == "rules" else "model_read+rules_decide"
        action = out.action or ({"type": "handover", "case_id": case_id, "reason": out.case_kind} if case_id else None)
        self.store.record_decision(
            event_id=event["event_id"], tenant=event["tenant"], sender=event["from"], language=lang, intent=u.intent,
            order_id=out.order.order_id if out.order else (u.order_ids[0] if u.order_ids else None),
            outcome=out.code, action=action, policy_version=out.policy, decided_by=decided_by, understanding=u.to_json(),
            reply=reply, model=u.model, tokens_in=u.tokens_in, tokens_out=u.tokens_out, cost_usd=cost,
            latency_ms=int((time.monotonic() - t0) * 1000), degraded=int(u.degraded))
        return self._result(reply, action, decided_by, {"outcome": out.code, "policy_version": out.policy, "language": lang,
                                                        "intent": u.intent, "degraded": u.degraded})

    def _failsafe(self, event, t0) -> dict:
        lang = "en"
        reply = replies.render("failsafe", lang)
        try:
            cid = self.store.open_case(event["event_id"], event["tenant"], event["from"], None, "agent_error", "Agent error. A human must reply.", lang)
            action = {"type": "handover", "case_id": cid, "reason": "agent_error"}
            self.store.record_decision(event_id=event["event_id"], tenant=event["tenant"], sender=event["from"], language=lang, outcome="failsafe",
                                       action=action, decided_by="system_fallback", reply=reply, latency_ms=int((time.monotonic() - t0) * 1000), degraded=1)
        except Exception:  # noqa: BLE001
            log.exception("could not even record the failsafe")
            action = {"type": "handover", "reason": "agent_error"}
        return self._result(reply, action, "system_fallback", {"outcome": "failsafe"})

    @staticmethod
    def _result(reply, action, decided_by, d) -> dict:
        return {"reply": reply, "action": action, "decided_by": decided_by,
                "decision": {k: d.get(k) for k in ("outcome", "policy_version", "language", "intent", "degraded")}}
