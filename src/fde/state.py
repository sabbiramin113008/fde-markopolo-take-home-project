"""Durable state the agent owns: order changes, handover cases, evidence claims, decisions.

  order_overrides  what the agent changed (cancel, new address). The cleaned CSV is never edited.
  cases            the queue of things a human must pick up, with a reason and a short summary.
  claims           a damaged-item claim waiting for evidence (a photo), then submitted.
  decisions        one row per customer message: what was understood, what was decided and
                   by whom, which policy version, the exact reply, tokens and cost.

A decision is keyed by event_id. If the service crashes after acting but before the event
is marked done, the re-run finds the stored decision and returns the same reply without
acting again. Every change is a compare-and-set in a transaction.
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from typing import Callable

SCHEMA = """
CREATE TABLE IF NOT EXISTS order_overrides (
    tenant TEXT NOT NULL, order_id TEXT NOT NULL,
    status TEXT, address TEXT, updated_at REAL NOT NULL, updated_by_event TEXT NOT NULL,
    PRIMARY KEY (tenant, order_id)
);
CREATE TABLE IF NOT EXISTS cases (
    case_id TEXT PRIMARY KEY, event_id TEXT NOT NULL, tenant TEXT NOT NULL, sender TEXT NOT NULL,
    order_id TEXT, kind TEXT NOT NULL, summary TEXT NOT NULL, language TEXT,
    state TEXT NOT NULL DEFAULT 'open', created_at REAL NOT NULL,
    UNIQUE (event_id, kind)
);
CREATE TABLE IF NOT EXISTS claims (
    claim_id TEXT PRIMARY KEY, tenant TEXT NOT NULL, sender TEXT NOT NULL, order_id TEXT NOT NULL,
    kind TEXT NOT NULL, language TEXT, state TEXT NOT NULL, refund_id TEXT,
    created_at REAL NOT NULL, updated_at REAL NOT NULL,
    UNIQUE (tenant, order_id, kind)
);
CREATE TABLE IF NOT EXISTS decisions (
    event_id TEXT PRIMARY KEY, tenant TEXT NOT NULL, sender TEXT NOT NULL,
    language TEXT, intent TEXT, order_id TEXT, outcome TEXT NOT NULL,
    action_json TEXT, policy_version TEXT, decided_by TEXT NOT NULL,
    understanding_json TEXT, reply TEXT,
    model TEXT, tokens_in INTEGER, tokens_out INTEGER, cost_usd REAL, latency_ms INTEGER,
    degraded INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL
);
"""


class Store:
    def __init__(self, db_path: str, clock: Callable[[], float] = time.time):
        self.db_path, self.clock = db_path, clock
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

    # ── order changes ─────────────────────────────────────────────
    def override(self, tenant: str, order_id: str) -> dict:
        with self._db() as c:
            r = c.execute("SELECT status, address FROM order_overrides WHERE tenant=? AND order_id=?",
                          (tenant, order_id)).fetchone()
            return {"status": r["status"], "address": r["address"]} if r else {"status": None, "address": None}

    def effective_status(self, order) -> str | None:
        return self.override(order.tenant, order.order_id)["status"] or order.status

    def change(self, order, event_id: str, *, allowed_statuses: list[str],
               status: str | None = None, address: str | None = None) -> tuple[bool, str | None]:
        """Compare-and-set: apply only if the CURRENT status is allowed. Returns (applied, current)."""
        now = self.clock()
        with self._db() as c:
            c.execute("BEGIN IMMEDIATE")
            r = c.execute("SELECT status, address, updated_by_event FROM order_overrides "
                          "WHERE tenant=? AND order_id=?", (order.tenant, order.order_id)).fetchone()
            if r and r["updated_by_event"] == event_id:          # the same event ran before a crash
                c.execute("COMMIT")
                return True, r["status"] or order.status
            current = (r["status"] if r and r["status"] else None) or order.status
            if current not in allowed_statuses:
                c.execute("COMMIT")
                return False, current
            new_status = status or current
            new_addr = address if address is not None else (r["address"] if r else None)
            c.execute("INSERT INTO order_overrides (tenant,order_id,status,address,updated_at,updated_by_event) "
                      "VALUES (?,?,?,?,?,?) ON CONFLICT(tenant,order_id) DO UPDATE SET status=excluded.status, "
                      "address=excluded.address, updated_at=excluded.updated_at, "
                      "updated_by_event=excluded.updated_by_event",
                      (order.tenant, order.order_id, new_status, new_addr, now, event_id))
            c.execute("COMMIT")
            return True, new_status

    # ── cases (the human queue) ───────────────────────────────────
    def open_case(self, event_id, tenant, sender, order_id, kind, summary, language=None) -> str:
        cid = uuid.uuid4().hex[:12]
        with self._db() as c:
            c.execute("INSERT OR IGNORE INTO cases (case_id,event_id,tenant,sender,order_id,kind,summary,language,"
                      "created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                      (cid, event_id, tenant, sender, order_id, kind, summary[:500], language, self.clock()))
            return c.execute("SELECT case_id FROM cases WHERE event_id=? AND kind=?", (event_id, kind)).fetchone()[0]

    def list_cases(self, brands, state="open") -> list[dict]:
        with self._db() as c:
            q = "SELECT * FROM cases WHERE state=? AND tenant IN (%s) ORDER BY created_at" % ",".join("?" * len(brands))
            return [dict(r) for r in c.execute(q, [state, *brands])]

    def cost_summary(self, brands) -> dict:
        """Messages, model share, average cost and latency from the stored decisions (what the brief asks to report)."""
        with self._db() as c:
            q = ("SELECT COUNT(*) n, SUM(model IS NOT NULL) model_n, SUM(degraded) degraded, "
                 "COALESCE(SUM(cost_usd),0) cost, COALESCE(SUM(tokens_in),0) tin, COALESCE(SUM(tokens_out),0) tout "
                 "FROM decisions WHERE tenant IN (%s)" % ",".join("?" * len(brands)))
            r = dict(c.execute(q, list(brands)).fetchone())
            lat = sorted(x[0] for x in c.execute("SELECT latency_ms FROM decisions WHERE tenant IN (%s) AND latency_ms IS NOT NULL"
                                                  % ",".join("?" * len(brands)), list(brands)))
        n = r["n"] or 0
        return {"messages": n, "model_read": r["model_n"] or 0, "degraded": r["degraded"] or 0,
                "cost_usd_total": round(r["cost"], 6), "cost_usd_per_message": round(r["cost"] / n, 6) if n else 0.0,
                "budget_usd_per_message": 0.005, "tokens_in": r["tin"], "tokens_out": r["tout"],
                "latency_ms_p50": lat[len(lat) // 2] if lat else None, "latency_ms_p95": lat[int(len(lat) * 0.95)] if lat else None}

    def count_outcomes(self, tenant: str, sender: str, outcome: str) -> int:
        with self._db() as c:
            return c.execute("SELECT COUNT(*) FROM decisions WHERE tenant=? AND sender=? AND outcome=?",
                             (tenant, sender, outcome)).fetchone()[0]

    def brand_metrics(self, brands) -> dict:
        """The same figures as cost_summary, one row per brand, plus open handovers."""
        out = {}
        for b in brands:
            m = self.cost_summary([b])
            with self._db() as c:
                m["open_cases"] = c.execute("SELECT COUNT(*) FROM cases WHERE state='open' AND tenant=?", (b,)).fetchone()[0]
            out[b] = m
        return out

    # ── evidence claims ───────────────────────────────────────────
    def claim(self, tenant, order_id, kind) -> dict | None:
        with self._db() as c:
            r = c.execute("SELECT * FROM claims WHERE tenant=? AND order_id=? AND kind=?",
                          (tenant, order_id, kind)).fetchone()
            return dict(r) if r else None

    def open_claim(self, tenant, sender, order_id, kind, language) -> dict:
        now = self.clock()
        with self._db() as c:
            c.execute("INSERT OR IGNORE INTO claims (claim_id,tenant,sender,order_id,kind,language,state,"
                      "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                      (uuid.uuid4().hex[:12], tenant, sender, order_id, kind, language, "awaiting_photo", now, now))
        return self.claim(tenant, order_id, kind)

    def open_claim_for_sender(self, tenant, sender) -> dict | None:
        with self._db() as c:
            r = c.execute("SELECT * FROM claims WHERE tenant=? AND sender=? AND state='awaiting_photo' "
                          "ORDER BY created_at DESC LIMIT 1", (tenant, sender)).fetchone()
            return dict(r) if r else None

    def submit_claim(self, claim_id: str, refund_id: str | None) -> None:
        with self._db() as c:
            c.execute("UPDATE claims SET state='submitted', refund_id=?, updated_at=? WHERE claim_id=?",
                      (refund_id, self.clock(), claim_id))

    # ── decisions (the audit record) ──────────────────────────────
    def decision(self, event_id: str) -> dict | None:
        with self._db() as c:
            r = c.execute("SELECT * FROM decisions WHERE event_id=?", (event_id,)).fetchone()
            if not r:
                return None
            d = dict(r)
            for k in ("action_json", "understanding_json"):
                d[k[:-5]] = json.loads(d.pop(k)) if d.get(k) else None
            return d

    def record_decision(self, **f) -> None:
        f["action_json"] = json.dumps(f.pop("action", None), ensure_ascii=False)
        f["understanding_json"] = json.dumps(f.pop("understanding", None), ensure_ascii=False)
        f.setdefault("created_at", self.clock())
        cols = ",".join(f)
        with self._db() as c:
            c.execute(f"INSERT OR IGNORE INTO decisions ({cols}) VALUES ({','.join('?' * len(f))})", list(f.values()))
