"""Approver API and page: the human step for refunds above BDT 2,000.

  GET  /approvals                 pending refunds for the approver's brands
  GET  /approvals/{id}            one refund with its order and audit trail
  POST /approvals/{id}/approve    approve
  POST /approvals/{id}/reject     reject, body {"reason": "..."}
  GET  /approver                  a small page that uses the API above

Rules:
  1. Fails closed. With no approver keys configured every endpoint answers 503.
  2. Each approver has their own secret key and an optional list of brands. An
     approver sees and decides only their brands. A refund from another brand
     answers 404, as if it did not exist.
  3. The approver's name comes from the key, never from the request body, so the
     audit trail cannot be forged by typing a different name.
  4. Customers have no path here. The webhook handler holds no approver key and the
     ledger's approve() is not reachable from any message.
  5. The decision is one compare-and-set in the ledger. If two approvers click at
     once, one gets 200 and the other gets 409 with who decided.
  6. Keys travel in a header, not a cookie, so there is no CSRF exposure. Key
     comparison is constant-time. Keys must be at least 16 characters.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

from fde.cleaning import TENANTS
from fde.ledger import APPROVED, AWAITING, REJECTED, RefundRefused

MIN_KEY_LEN = 16


@dataclass(frozen=True)
class Approver:
    name: str
    brands: frozenset


def parse_approver_keys(spec: str | None) -> dict[str, Approver]:
    """'rahim:KEY1:aurora+bytekart,karim:KEY2' -> {key: Approver}. Brands default to all."""
    out: dict[str, Approver] = {}
    for part in (spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        bits = part.split(":")
        if len(bits) not in (2, 3) or not bits[0].strip() or not bits[1]:
            raise ValueError("approver spec must be name:key[:brand+brand]")
        name, key = bits[0].strip(), bits[1]
        if len(key) < MIN_KEY_LEN:
            raise ValueError(f"key for {name} is shorter than {MIN_KEY_LEN} characters")
        brands = frozenset(bits[2].split("+")) if len(bits) == 3 else frozenset(TENANTS)
        if not brands <= set(TENANTS):
            raise ValueError(f"unknown brand for {name}: {sorted(brands - set(TENANTS))}")
        if key in out:
            raise ValueError("two approvers share a key")
        out[key] = Approver(name, brands)
    return out


def mask_phone(phone: str) -> str:
    return phone[:6] + "****" + phone[-3:] if len(phone) >= 10 else "****"


def _approver(request: Request) -> Approver:
    state = request.app.state
    if state.ledger is None or not state.approver_keys:
        raise HTTPException(503, "approver API is not configured")
    token = request.headers.get("x-approver-key") or ""
    auth = request.headers.get("authorization", "")
    if not token and auth.lower().startswith("bearer "):
        token = auth[7:].strip()
    found = None
    for key, who in state.approver_keys.items():          # no early exit: constant time per key
        if hmac.compare_digest(key.encode(), token.encode()):
            found = who
    if found is None:
        raise HTTPException(401, "missing or wrong approver key")
    return found


def _visible(row: dict | None, who: Approver) -> dict:
    if row is None or row["tenant"] not in who.brands:
        raise HTTPException(404, "unknown refund")
    return row


def _card(request: Request, row: dict) -> dict:
    o = request.app.state.orders.lookup(row["tenant"], row["order_id"])
    ledger_limit = request.app.state.ledger.auto_limit
    return {
        "refund_id": row["refund_id"], "state": row["state"], "tenant": row["tenant"],
        "order_id": row["order_id"], "amount_bdt": row["amount_bdt"],
        "over_limit_by": max(0, row["amount_bdt"] - ledger_limit),
        "customer": mask_phone(row["customer_phone"]),
        "age_seconds": max(0, int(time.time() - row["created_at"])),
        "requested_by_kind": row["requested_by"].split(":")[0],
        "approved_by": row["approved_by"],
        "order": None if o is None else {
            "item": o.item, "qty": o.qty, "total_bdt": o.total_bdt, "status": o.status,
            "order_date": o.order_date.isoformat() if o.order_date else None},
        "policy_version": row["policy_version"],
        "evidence": request.app.state.ledger.evidence(row["refund_id"]),
    }


def build_router() -> APIRouter:
    r = APIRouter()

    @r.get("/approvals")
    def pending(request: Request):
        who = _approver(request)
        rows = [x for x in request.app.state.ledger.pending_approvals() if x["tenant"] in who.brands]
        return {"approver": who.name, "pending": [_card(request, x) for x in rows]}

    @r.get("/cases")
    def cases(request: Request):
        """Things the agent handed to a person. Same key and brand scoping as approvals."""
        who = _approver(request)
        rows = request.app.state.store.list_cases(sorted(who.brands))
        for x in rows:
            x["sender"] = mask_phone(x["sender"])
        return {"approver": who.name, "cases": rows}

    @r.get("/metrics")
    def metrics(request: Request):
        """Cost and latency per message, from the stored decisions. Same key and brand scoping."""
        who = _approver(request)
        return {"approver": who.name, **request.app.state.store.cost_summary(sorted(who.brands))}

    @r.get("/decisions/{event_id}")
    def decision(event_id: str, request: Request):
        """Audit view of one message: what was understood, decided, by whom, under which policy."""
        who = _approver(request)
        d = request.app.state.store.decision(event_id)
        if d is None or d["tenant"] not in who.brands:
            raise HTTPException(404, "unknown event")
        d["sender"] = mask_phone(d["sender"])
        return d

    @r.get("/approvals/{refund_id}")
    def detail(refund_id: str, request: Request):
        who = _approver(request)
        row = _visible(request.app.state.ledger.get(refund_id), who)
        trail = [{"at": a["at"], "actor": a["actor"], "event": a["event"],
                  "from": a["from_state"], "to": a["to_state"], "detail": json.loads(a["detail"]) if a["detail"] else None}
                 for a in request.app.state.ledger.audit(refund_id)]
        return {**_card(request, row), "audit": trail}

    def decide(request: Request, refund_id: str, kind: str, reason: str = ""):
        who = _approver(request)
        led = request.app.state.ledger
        _visible(led.get(refund_id), who)
        try:
            res = led.approve(refund_id, who.name) if kind == "approve" else led.reject(refund_id, who.name, reason)
        except RefundRefused as e:
            raise HTTPException(400, str(e))
        want = APPROVED if kind == "approve" else REJECTED
        if res["changed"]:
            return {"changed": True, "state": res["state"], "decided_by": who.name}
        # Not changed. Same person repeating the same decision is fine (a double click).
        if res["state"] != AWAITING and res["approved_by"] == who.name and \
                (res["state"] == want or (kind == "approve" and res["state"] not in (REJECTED,))):
            return {"changed": False, "state": res["state"], "decided_by": who.name,
                    "note": "already applied"}
        return JSONResponse({"changed": False, "state": res["state"], "decided_by": res["approved_by"],
                             "error": res.get("note", "already decided")}, status_code=409)

    @r.post("/approvals/{refund_id}/approve")
    def approve(refund_id: str, request: Request):
        return decide(request, refund_id, "approve")

    @r.post("/approvals/{refund_id}/reject")
    async def reject(refund_id: str, request: Request):
        try:
            body = await request.json()
        except ValueError:
            body = {}
        reason = str(body.get("reason", ""))[:300] if isinstance(body, dict) else ""
        return decide(request, refund_id, "reject", reason)

    @r.get("/approver", response_class=HTMLResponse)
    def page():
        return HTMLResponse(PAGE, headers={
            "Content-Security-Policy": ("default-src 'none'; connect-src 'self'; "
                                        f"script-src 'sha256-{_SCRIPT_HASH}'; style-src 'unsafe-inline'; "
                                        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"),
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    return r


SCRIPT = r"""
const $ = (id) => document.getElementById(id);
let key = "";
async function api(path, opts = {}) {
  const res = await fetch(path, {...opts, headers: {...(opts.headers || {}), "X-Approver-Key": key,
                                                       "Content-Type": "application/json"}});
  let body = {}; try { body = await res.json(); } catch (e) {}
  return {ok: res.ok, status: res.status, body};
}
function cell(tr, text) { const td = document.createElement("td"); td.textContent = text; tr.appendChild(td); return td; }
function fmtAge(s) { return s < 90 ? s + "s" : s < 5400 ? Math.round(s / 60) + "m" : Math.round(s / 3600) + "h"; }
async function decide(id, kind) {
  let body = "{}";
  if (kind === "reject") { const reason = prompt("Reason for rejecting (shown in the audit trail):"); if (reason === null) return; body = JSON.stringify({reason}); }
  const r = await api("/approvals/" + encodeURIComponent(id) + "/" + kind, {method: "POST", body});
  $("msg").textContent = r.ok ? (r.body.changed ? "Done: " + r.body.state : "Already applied") :
    (r.status === 409 ? "Someone else already decided: " + (r.body.decided_by || "") : "Error " + r.status);
  load();
}
async function load() {
  key = $("key").value.trim();
  const r = await api("/approvals");
  const tb = $("rows"); tb.textContent = "";
  if (!r.ok) { $("msg").textContent = r.status === 401 ? "Wrong key." : "Error " + r.status; return; }
  $("who").textContent = "Signed in as " + r.body.approver;
  if (!r.body.pending.length) { $("msg").textContent = "Nothing waiting for approval."; return; }
  for (const p of r.body.pending) {
    const tr = document.createElement("tr");
    cell(tr, p.tenant); cell(tr, p.order_id);
    cell(tr, p.order ? p.order.item + " x" + p.order.qty + " (" + p.order.status + ")" : "unknown order");
    cell(tr, "BDT " + p.amount_bdt + (p.order ? " of " + p.order.total_bdt : ""));
    cell(tr, p.customer); cell(tr, fmtAge(p.age_seconds));
    const ev = p.evidence, mv = ev && ev.model_verdict;
    cell(tr, !ev ? "none" : mv ? "Photo: model says " + mv.verdict.replace("_", " ") + (mv.note ? ". " + mv.note : "") : "Photo, not checked");
    const act = document.createElement("td");
    for (const kind of ["approve", "reject"]) {
      const b = document.createElement("button"); b.textContent = kind; b.className = kind;
      b.addEventListener("click", () => decide(p.refund_id, kind)); act.appendChild(b);
    }
    tr.appendChild(act); tb.appendChild(tr);
  }
  $("msg").textContent = r.body.pending.length + " waiting.";
}
$("load").addEventListener("click", load);
"""
_SCRIPT_HASH = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()

PAGE = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Refund approvals</title>
<style>
body{{font:15px system-ui,sans-serif;margin:2rem auto;max-width:60rem;padding:0 1rem;color:#1a1a1a}}
table{{border-collapse:collapse;width:100%;margin-top:1rem}} th,td{{text-align:left;padding:.5rem;border-bottom:1px solid #ddd}}
button{{padding:.35rem .8rem;margin-right:.3rem;border:1px solid #888;border-radius:4px;background:#fff;cursor:pointer}}
button.approve{{border-color:#1a7f37;color:#1a7f37}} button.reject{{border-color:#b42318;color:#b42318}}
input{{padding:.4rem;width:20rem}} #msg,#who{{margin-top:.8rem;color:#444}}
</style></head><body>
<h1>Refund approvals</h1>
<p>Refunds above BDT 2,000 wait here for a person to decide.</p>
<input id="key" type="password" placeholder="Your approver key" autocomplete="off">
<button id="load">Load</button>
<div id="who"></div>
<table><thead><tr><th>Brand</th><th>Order</th><th>Item</th><th>Refund</th><th>Customer</th><th>Waiting</th><th>Evidence</th><th></th></tr></thead>
<tbody id="rows"></tbody></table>
<div id="msg"></div>
<script>{SCRIPT}</script>
</body></html>"""
