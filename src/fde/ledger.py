"""Refund ledger: the single place where money moves.

Invariants (each one has a test):
  1. At most one live refund per (tenant, order_id), ever. Enforced by a partial
     unique index, not by application code, so no race can break it.
  2. Nothing is sent to the provider before it is approved. Amounts above
     AUTO_LIMIT_BDT wait in `awaiting_approval` for a named human.
  3. The ledger row is written BEFORE any provider call, and its idempotency key
     is fixed at creation. Every retry, crash recovery or reconcile reuses it.
  4. A timeout or crash means "unknown", never "failed". Unknown outcomes are
     reconciled against the provider's own list before anything is sent again.
  5. Only a worker holding the current claim token may write the outcome, so a
     slow or stale worker cannot overwrite a newer one.
  6. Every state change writes an audit row in the same transaction: who, what,
     from which state to which, with what detail, and when.
  7. A refund can only be asked for by the owner of the order, in the right
     brand, on an order that is not locked, for no more than the order total.
  8. Money is integer taka.

States:
  awaiting_approval -> approved | rejected
  approved          -> sending -> succeeded | approved (retry) | failed | needs_review
  Terminal: succeeded, failed, rejected, needs_review (needs_review is a human's job).
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from typing import Callable

from fde.cleaning import Order
from fde.payments import CONFLICT, OK, PERMANENT, PaymentClient, PaymentUnavailable

AUTO_LIMIT_BDT = 2000          # refunds ABOVE this need a human
AWAITING, APPROVED, SENDING = "awaiting_approval", "approved", "sending"
SUCCEEDED, FAILED, REJECTED, REVIEW = "succeeded", "failed", "rejected", "needs_review"
LIVE_BLOCKING = f"state NOT IN ('{FAILED}','{REJECTED}')"

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS refunds (
    refund_id          TEXT PRIMARY KEY,
    tenant             TEXT NOT NULL,
    order_id           TEXT NOT NULL,
    customer_phone     TEXT NOT NULL,
    amount_bdt         INTEGER NOT NULL CHECK (amount_bdt > 0),
    idempotency_key    TEXT NOT NULL UNIQUE,
    state              TEXT NOT NULL,
    requested_by       TEXT NOT NULL,
    approved_by        TEXT,
    approved_at        REAL,
    attempts           INTEGER NOT NULL DEFAULT 0,
    maybe_sent         INTEGER NOT NULL DEFAULT 0,
    claim_token        TEXT,
    lease_until        REAL,
    next_attempt_at    REAL NOT NULL DEFAULT 0,
    provider_refund_id TEXT,
    last_error         TEXT,
    policy_version     TEXT,
    created_at         REAL NOT NULL,
    updated_at         REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_live_refund_per_order
    ON refunds (tenant, order_id) WHERE {LIVE_BLOCKING};
CREATE TABLE IF NOT EXISTS refund_audit (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    refund_id  TEXT NOT NULL,
    at         REAL NOT NULL,
    actor      TEXT NOT NULL,
    event      TEXT NOT NULL,
    from_state TEXT,
    to_state   TEXT,
    detail     TEXT
);
"""


class RefundRefused(Exception):
    """The request was refused. `code` says why. Nothing was written."""
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class RefundLedger:
    def __init__(self, db_path: str, payments: PaymentClient, clock: Callable[[], float] = time.time,
                 auto_limit: int = AUTO_LIMIT_BDT, max_attempts: int = 8, lease_seconds: float = 60.0,
                 backoff: Callable[[int], float] = lambda n: min(2 ** n, 60)):
        self.db_path, self.payments, self.clock = db_path, payments, clock
        self.auto_limit, self.max_attempts, self.lease_seconds = auto_limit, max_attempts, lease_seconds
        self.backoff = backoff
        with self._db() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _db(self):
        c = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        c.row_factory = sqlite3.Row
        try:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=FULL")
            yield c
        finally:
            c.close()

    def _audit(self, c, refund_id, actor, event, frm=None, to=None, detail=None):
        c.execute("INSERT INTO refund_audit (refund_id,at,actor,event,from_state,to_state,detail) "
                  "VALUES (?,?,?,?,?,?,?)",
                  (refund_id, self.clock(), actor, event, frm, to,
                   json.dumps(detail, ensure_ascii=False) if detail is not None else None))

    # ── 1. request ────────────────────────────────────────────────
    def request(self, order: Order, requester_phone: str, amount_bdt: int,
                requested_by: str = "customer", policy_version: str | None = None,
                require_approval: bool = False, evidence: dict | None = None) -> dict:
        """Create a refund request. Returns the refund, `duplicate=True` if one is already live."""
        if isinstance(amount_bdt, bool) or not isinstance(amount_bdt, int) or amount_bdt <= 0:
            raise RefundRefused("amount_invalid", "amount must be a positive whole number of taka")
        if order.phone != requester_phone:
            raise RefundRefused("not_your_order", "this order does not belong to the requester")
        if order.locked or order.total_bdt is None:
            raise RefundRefused("order_locked", f"order needs human review: {order.quarantine}")
        if amount_bdt > order.total_bdt:
            raise RefundRefused("exceeds_order_total", f"{amount_bdt} is more than the order total {order.total_bdt}")

        refund_id = uuid.uuid4().hex
        now = self.clock()
        with self._db() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                live = c.execute(f"SELECT * FROM refunds WHERE tenant=? AND order_id=? AND {LIVE_BLOCKING}",
                                 (order.tenant, order.order_id)).fetchone()
                if live:
                    c.execute("COMMIT")
                    return {**self._view(live), "duplicate": True,
                            "same_amount": live["amount_bdt"] == amount_bdt}
                needs_human = amount_bdt > self.auto_limit or require_approval
                state = AWAITING if needs_human else APPROVED
                c.execute("INSERT INTO refunds (refund_id,tenant,order_id,customer_phone,amount_bdt,"
                          "idempotency_key,state,requested_by,approved_by,approved_at,policy_version,"
                          "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (refund_id, order.tenant, order.order_id, requester_phone, amount_bdt,
                           f"fde-refund-{refund_id}", state, requested_by,
                           None if needs_human else f"policy:auto<={self.auto_limit}",
                           None if needs_human else now, policy_version, now, now))
                self._audit(c, refund_id, requested_by, "requested", None, None,
                            {"amount_bdt": amount_bdt, "order_total": order.total_bdt,
                             **({"evidence": evidence} if evidence else {})})
                self._audit(c, refund_id, "policy", "routed", None, state,
                            {"rule": ("approval required by caller (unverified evidence)" if require_approval and amount_bdt <= self.auto_limit
                                       else f"amount {'>' if needs_human else '<='} {self.auto_limit}")})
                c.execute("COMMIT")
            except BaseException:
                if c.in_transaction:
                    c.execute("ROLLBACK")
                raise
            return {**self._view(self._row(c, refund_id)), "duplicate": False}

    # ── 2. approval ───────────────────────────────────────────────
    def approve(self, refund_id: str, approver: str) -> dict:
        return self._decide(refund_id, approver, APPROVED, "approved", None)

    def reject(self, refund_id: str, approver: str, reason: str = "") -> dict:
        return self._decide(refund_id, approver, REJECTED, "rejected", reason)

    def _decide(self, refund_id, approver, new_state, event, reason):
        if not isinstance(approver, str) or not approver.strip():
            raise RefundRefused("approver_required", "a named approver is required")
        now = self.clock()
        with self._db() as c:
            c.execute("BEGIN IMMEDIATE")
            row = self._row(c, refund_id)
            if row is None:
                c.execute("COMMIT")
                raise RefundRefused("unknown_refund", refund_id)
            # Compare-and-set: only one decision can ever take effect.
            cur = c.execute("UPDATE refunds SET state=?, approved_by=?, approved_at=?, updated_at=? "
                            "WHERE refund_id=? AND state=?",
                            (new_state, approver, now, now, refund_id, AWAITING))
            if cur.rowcount == 1:
                self._audit(c, refund_id, f"approver:{approver}", event, AWAITING, new_state,
                            {"reason": reason} if reason else None)
                c.execute("COMMIT")
                return {**self._view(self._row(c, refund_id)), "changed": True}
            c.execute("COMMIT")
            row = self._row(c, refund_id)
            return {**self._view(row), "changed": False,
                    "note": f"already decided by {row['approved_by']}, state is {row['state']}"}

    # ── 3. sending (worker) ───────────────────────────────────────
    def process_due(self, limit: int = 20) -> list[dict]:
        now = self.clock()
        with self._db() as c:
            ids = [r["refund_id"] for r in c.execute(
                "SELECT refund_id FROM refunds WHERE (state=? AND next_attempt_at<=?) "
                "OR (state=? AND lease_until<?) ORDER BY created_at LIMIT ?",
                (APPROVED, now, SENDING, now, limit))]
        return [r for r in (self.process_one(i) for i in ids) if r]

    def process_one(self, refund_id: str) -> dict | None:
        claim = self._claim(refund_id)
        if claim is None:
            return None
        token, row = claim
        if row["attempts"] > self.max_attempts:
            return self._finish(refund_id, token, REVIEW, "attempts_exhausted", "worker")

        # Unknown earlier outcome? Ask the provider before sending anything again.
        if row["maybe_sent"]:
            try:
                found = self.payments.list_refunds(row["tenant"], row["order_id"])
            except PaymentUnavailable as e:
                return self._finish(refund_id, token, APPROVED, f"reconcile_unavailable:{e}", "worker", retry=True)
            if len(found) > 1:
                return self._finish(refund_id, token, REVIEW, f"DUPLICATE_AT_PROVIDER:{len(found)}", "reconcile")
            if len(found) == 1:
                if int(found[0]["amount_bdt"]) != row["amount_bdt"]:
                    return self._finish(refund_id, token, REVIEW, "provider_amount_differs", "reconcile")
                return self._finish(refund_id, token, SUCCEEDED, "found_at_provider", "reconcile",
                                    provider_id=found[0].get("refund_id"))

        res = self.payments.refund(row["tenant"], row["order_id"], row["amount_bdt"], row["idempotency_key"])
        if res.outcome == OK:
            return self._finish(refund_id, token, SUCCEEDED, "provider_ok", "worker", provider_id=res.provider_refund_id)
        if res.outcome == PERMANENT:
            return self._finish(refund_id, token, FAILED, f"provider_rejected:{res.detail}", "worker")
        if res.outcome == CONFLICT:
            return self._finish(refund_id, token, REVIEW, "idempotency_conflict", "worker")
        return self._finish(refund_id, token, APPROVED, f"retry:{res.detail}", "worker", retry=True)

    def _claim(self, refund_id):
        now, token = self.clock(), uuid.uuid4().hex
        with self._db() as c:
            c.execute("BEGIN IMMEDIATE")
            row = self._row(c, refund_id)
            due = row and ((row["state"] == APPROVED and row["next_attempt_at"] <= now) or
                           (row["state"] == SENDING and (row["lease_until"] or 0) < now))
            if not due:
                c.execute("COMMIT")
                return None
            was = row["state"]
            c.execute("UPDATE refunds SET state=?, claim_token=?, lease_until=?, attempts=attempts+1, "
                      "maybe_sent=1, updated_at=? WHERE refund_id=?",
                      (SENDING, token, now + self.lease_seconds, now, refund_id))
            self._audit(c, refund_id, "worker", "claimed", was, SENDING,
                        {"attempt": row["attempts"] + 1, "resumed_after_crash": was == SENDING})
            c.execute("COMMIT")
            return token, self._row(c, refund_id)

    def _finish(self, refund_id, token, new_state, detail, actor, provider_id=None, retry=False):
        now = self.clock()
        with self._db() as c:
            c.execute("BEGIN IMMEDIATE")
            row = self._row(c, refund_id)
            nxt = now + self.backoff(row["attempts"]) if retry else row["next_attempt_at"]
            if retry and row["attempts"] >= self.max_attempts:
                new_state, detail, retry = REVIEW, f"attempts_exhausted ({detail})", False
            # Only the worker holding the current claim may write the outcome.
            cur = c.execute("UPDATE refunds SET state=?, last_error=?, provider_refund_id=COALESCE(?,provider_refund_id), "
                            "next_attempt_at=?, claim_token=NULL, lease_until=NULL, updated_at=? "
                            "WHERE refund_id=? AND claim_token=? AND state=?",
                            (new_state, detail, provider_id, nxt, now, refund_id, token, SENDING))
            if cur.rowcount == 0:
                c.execute("COMMIT")
                return {"refund_id": refund_id, "stale": True}
            self._audit(c, refund_id, actor, "outcome", SENDING, new_state, {"detail": detail})
            c.execute("COMMIT")
            return self._view(self._row(c, refund_id))

    # ── 4. reconciliation job ─────────────────────────────────────
    def reconcile_all(self) -> list[dict]:
        """Compare the ledger with the provider. Flag anything that does not match."""
        problems = []
        with self._db() as c:
            rows = c.execute("SELECT * FROM refunds WHERE state IN (?,?,?)", (SUCCEEDED, SENDING, REVIEW)).fetchall()
        for r in rows:
            try:
                found = self.payments.list_refunds(r["tenant"], r["order_id"])
            except PaymentUnavailable:
                continue
            if len(found) > 1:
                problems.append({"refund_id": r["refund_id"], "tenant": r["tenant"], "problem": "duplicate_at_provider", "count": len(found)})
            elif r["state"] == SUCCEEDED and len(found) == 0:
                problems.append({"refund_id": r["refund_id"], "tenant": r["tenant"], "problem": "ledger_says_paid_provider_has_none"})
        return problems

    def reconcile_and_record(self) -> list[dict]:
        """Run the reconciliation, write each new mismatch to the audit trail once, and remember the result
        so the dashboard can alert on it. The worker calls this at start-up and on a timer."""
        problems = self.reconcile_all()
        with self._db() as c:
            for p in problems:
                detail = json.dumps(p, ensure_ascii=False)
                if not c.execute("SELECT 1 FROM refund_audit WHERE refund_id=? AND event='reconcile_problem' AND detail=?",
                                 (p["refund_id"], detail)).fetchone():
                    self._audit(c, p["refund_id"], "reconcile", "reconcile_problem", detail=p)
        self.last_reconcile = {"at": self.clock(), "problems": problems}
        return problems

    def reconcile_problems(self, tenant: str) -> int:
        """Mismatches found by the latest reconciliation for one brand."""
        last = getattr(self, "last_reconcile", None)
        return sum(1 for p in (last["problems"] if last else []) if p.get("tenant") == tenant)

    # ── reads ─────────────────────────────────────────────────────
    @staticmethod
    def _row(c, refund_id):
        return c.execute("SELECT * FROM refunds WHERE refund_id=?", (refund_id,)).fetchone()

    @staticmethod
    def _view(row) -> dict:
        keys = ("refund_id", "tenant", "order_id", "customer_phone", "amount_bdt", "state", "requested_by",
                "approved_by", "attempts", "provider_refund_id", "last_error", "policy_version",
                "idempotency_key", "created_at")
        return {k: row[k] for k in keys}

    def get(self, refund_id: str) -> dict | None:
        with self._db() as c:
            r = self._row(c, refund_id)
            return self._view(r) if r else None

    def for_order(self, tenant: str, order_id: str) -> list[dict]:
        with self._db() as c:
            return [self._view(r) for r in c.execute(
                "SELECT * FROM refunds WHERE tenant=? AND order_id=? ORDER BY created_at", (tenant, order_id))]

    def pending_approvals(self, tenant: str | None = None) -> list[dict]:
        with self._db() as c:
            q, a = "SELECT * FROM refunds WHERE state=?", [AWAITING]
            if tenant:
                q, a = q + " AND tenant=?", a + [tenant]
            return [self._view(r) for r in c.execute(q + " ORDER BY created_at", a)]

    def brand_summary(self, tenant: str) -> dict:
        """Refund counts by state and the age of the oldest refund waiting for a person."""
        with self._db() as c:
            counts = {r["state"]: r["n"] for r in c.execute(
                "SELECT state, COUNT(*) n FROM refunds WHERE tenant=? GROUP BY state", (tenant,))}
            old = c.execute("SELECT MIN(created_at) FROM refunds WHERE tenant=? AND state=?", (tenant, AWAITING)).fetchone()[0]
        return {"by_state": counts, "pending_approvals": counts.get(AWAITING, 0),
                "failed": counts.get(FAILED, 0) + counts.get(REVIEW, 0),
                "oldest_pending_seconds": int(self.clock() - old) if old else 0}

    def evidence(self, refund_id: str) -> dict | None:
        """What the request rested on (for example a photo and the model's note), for the approver."""
        with self._db() as c:
            r = c.execute("SELECT detail FROM refund_audit WHERE refund_id=? AND event='requested' ORDER BY id LIMIT 1",
                          (refund_id,)).fetchone()
        try:
            return (json.loads(r["detail"]) or {}).get("evidence") if r and r["detail"] else None
        except ValueError:
            return None

    def audit(self, refund_id: str) -> list[dict]:
        with self._db() as c:
            return [dict(r) for r in c.execute(
                "SELECT at,actor,event,from_state,to_state,detail FROM refund_audit WHERE refund_id=? ORDER BY id",
                (refund_id,))]
