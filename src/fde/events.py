"""Durable event intake: dedupe by event_id and process in `seq` order.

Rules (the delivery-problems requirement):
  1. An event_id is processed once. A repeat returns the stored result.
     The same event_id with a different payload is a conflict, never processed.
  2. A conversation is (tenant, sender). Inside it, events run in `seq` order,
     one at a time, starting at seq 1. A message that arrives early is HELD until
     the earlier ones are done, then released in order.
  3. A gap that never fills (a lost message) is skipped after HOLD_SECONDS so one
     missing message cannot freeze a customer forever. The skip is recorded.
  4. A new event_id carrying a seq that was already handled is IGNORED only if its
     text is identical to what was handled at that seq (a re-send under a fresh id).
     If the text differs it is a different message that collided on seq (the sample
     data has this: e07 and e09). It is processed on arrival, flagged late=True,
     and never dropped. Losing a real customer message is worse than an odd order.
  5. State is in SQLite (WAL). After a crash, events that were mid-processing are
     put back to pending on start-up. The handler must therefore be idempotent for
     anything that moves money, which the refund ledger will guarantee later.

The handler is a plain function: handler(event: dict) -> dict. A handler that
raises produces a safe fallback result and is recorded as failed. It is never
retried automatically, because it may already have acted.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from collections import defaultdict
from contextlib import contextmanager
from typing import Callable

from fde.cleaning import TENANTS

HOLD_SECONDS = 30.0
REQUIRED = ("event_id", "tenant", "from", "seq", "sent_at", "text")

PENDING, PROCESSING, DONE, FAILED, IGNORED = "pending", "processing", "done", "failed", "ignored"

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    event_id     TEXT PRIMARY KEY,
    tenant       TEXT NOT NULL,
    sender       TEXT NOT NULL,
    seq          INTEGER NOT NULL,
    sent_at      TEXT NOT NULL,
    text         TEXT NOT NULL,
    attachments  TEXT,
    payload_hash TEXT NOT NULL,
    status       TEXT NOT NULL,
    result_json  TEXT,
    received_at  REAL NOT NULL,
    done_at      REAL
);
CREATE INDEX IF NOT EXISTS events_conv ON events (tenant, sender, seq);
CREATE TABLE IF NOT EXISTS gaps (
    tenant TEXT NOT NULL, sender TEXT NOT NULL,
    from_seq INTEGER NOT NULL, to_seq INTEGER NOT NULL, skipped_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS conversations (
    tenant   TEXT NOT NULL,
    sender   TEXT NOT NULL,
    next_seq INTEGER NOT NULL,
    PRIMARY KEY (tenant, sender)
);
"""


class InvalidEvent(ValueError):
    pass


class EventConflict(Exception):
    """Same event_id, different payload."""


def validate(event: object) -> dict:
    if not isinstance(event, dict):
        raise InvalidEvent("event must be a JSON object")
    missing = [k for k in REQUIRED if k not in event]
    if missing:
        raise InvalidEvent(f"missing fields: {', '.join(missing)}")
    if not all(isinstance(event[k], str) and event[k].strip() for k in ("event_id", "from", "sent_at")):
        raise InvalidEvent("event_id, from and sent_at must be non-empty strings")
    if not isinstance(event["text"], str):
        raise InvalidEvent("text must be a string")
    if event["tenant"] not in TENANTS:
        raise InvalidEvent(f"unknown tenant: {event['tenant']!r}")
    att = event.get("attachments")
    if att is not None and not (isinstance(att, list) and len(att) <= 10):
        raise InvalidEvent("attachments must be a list of at most 10 items")
    seq = event["seq"]
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
        raise InvalidEvent("seq must be an integer >= 1")
    return event


def payload_hash(event: dict) -> str:
    core = {k: event[k] for k in REQUIRED}
    core["attachments"] = event.get("attachments") or []
    return hashlib.sha256(json.dumps(core, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _fallback(reason: str) -> dict:
    return {"reply": "Sorry, something went wrong on our side. A teammate will follow up "
                     "with you shortly. Nothing has been changed on your order.",
            "action": {"type": "handover", "reason": reason},
            "decided_by": "system_fallback"}


class EventPipeline:
    def __init__(self, db_path: str, handler: Callable[[dict], dict],
                 hold_seconds: float = HOLD_SECONDS, clock: Callable[[], float] = time.time):
        self.db_path = db_path
        self.handler = handler
        self.hold_seconds = hold_seconds
        self.clock = clock
        self._conv_locks: dict[tuple[str, str], threading.Lock] = defaultdict(threading.Lock)
        self._locks_guard = threading.Lock()
        with self._db() as c:
            c.executescript(SCHEMA)
            if "attachments" not in [r["name"] for r in c.execute("PRAGMA table_info(events)")]:
                c.execute("ALTER TABLE events ADD COLUMN attachments TEXT")      # databases made before attachments
        self.recover()

    # ── plumbing ──────────────────────────────────────────────────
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

    def _lock_for(self, tenant: str, sender: str) -> threading.Lock:
        with self._locks_guard:
            return self._conv_locks[(tenant, sender)]

    def recover(self) -> int:
        """After a crash: events left mid-processing go back to pending."""
        with self._db() as c:
            return c.execute("UPDATE events SET status=? WHERE status=?", (PENDING, PROCESSING)).rowcount

    # ── public API ────────────────────────────────────────────────
    def ingest(self, event: object) -> dict:
        ev = validate(event)
        tenant, sender = ev["tenant"], ev["from"]
        with self._lock_for(tenant, sender):
            with self._db() as c:
                state = self._store(c, ev)
                released = self._drain(c, tenant, sender) if state != "done_existing" else []
                resp = self._response(c, ev["event_id"], duplicate=(state != "new"))
            resp["released"] = [r for r in released if r != ev["event_id"]]
            return resp

    def get(self, event_id: str) -> dict | None:
        with self._db() as c:
            return self._response(c, event_id) if self._row(c, event_id) else None

    def sweep(self) -> list[str]:
        """Run held messages whose gap has waited past hold_seconds, and anything left pending after a crash.
        Without this a held message waits until the same customer writes again."""
        with self._db() as c:
            due = c.execute("SELECT tenant, sender FROM events WHERE status=? GROUP BY tenant, sender "
                            "HAVING MIN(received_at) <= ?", (PENDING, self.clock() - self.hold_seconds)).fetchall()
        ran: list[str] = []
        for r in due:
            with self._lock_for(r["tenant"], r["sender"]), self._db() as c:
                ran += self._drain(c, r["tenant"], r["sender"])
        return ran

    def tenant_of(self, event_id: str) -> str | None:
        with self._db() as c:
            row = self._row(c, event_id)
            return row["tenant"] if row else None

    # ── internals ─────────────────────────────────────────────────
    @staticmethod
    def _row(c, event_id):
        return c.execute("SELECT * FROM events WHERE event_id=?", (event_id,)).fetchone()

    def _store(self, c, ev: dict) -> str:
        """Insert once. Returns 'new', 'done_existing' or 'pending_existing'."""
        h = payload_hash(ev)
        c.execute("BEGIN IMMEDIATE")
        try:
            row = self._row(c, ev["event_id"])
            if row:
                c.execute("COMMIT")
                if row["payload_hash"] != h:
                    raise EventConflict(f"event_id {ev['event_id']} was already used with different content")
                return "pending_existing" if row["status"] == PENDING else "done_existing"
            conv = c.execute("SELECT next_seq FROM conversations WHERE tenant=? AND sender=?",
                             (ev["tenant"], ev["from"])).fetchone()
            if conv is None:
                c.execute("INSERT INTO conversations VALUES (?,?,1)", (ev["tenant"], ev["from"]))
                next_seq = 1
            else:
                next_seq = conv["next_seq"]
            now = self.clock()
            same = c.execute("SELECT 1 FROM events WHERE tenant=? AND sender=? AND seq=? AND text=? "
                             "AND status IN (?,?,?)", (ev["tenant"], ev["from"], ev["seq"], ev["text"],
                                                       DONE, FAILED, IGNORED)).fetchone()
            if ev["seq"] < next_seq and same:
                status, result, done = IGNORED, json.dumps({
                    "reply": None, "action": None, "decided_by": "seq_guard",
                    "note": f"seq {ev['seq']} was already handled for this conversation"}), now
            else:
                status, result, done = PENDING, None, None
            att = json.dumps(ev["attachments"]) if ev.get("attachments") else None
            c.execute("INSERT INTO events (event_id,tenant,sender,seq,sent_at,text,attachments,payload_hash,status,"
                      "result_json,received_at,done_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                      (ev["event_id"], ev["tenant"], ev["from"], ev["seq"], ev["sent_at"], ev["text"],
                       att, h, status, result, now, done))
            c.execute("COMMIT")
            return "new"
        except BaseException:
            if c.in_transaction:
                c.execute("ROLLBACK")
            raise

    def _drain(self, c, tenant: str, sender: str) -> list[str]:
        """Run every pending event that is next in line. Returns the event_ids it ran."""
        ran: list[str] = []
        while True:
            conv = c.execute("SELECT next_seq FROM conversations WHERE tenant=? AND sender=?",
                             (tenant, sender)).fetchone()
            next_seq = conv["next_seq"]
            # Late messages (seq already passed, different content) run first, in arrival order.
            row = c.execute("SELECT * FROM events WHERE tenant=? AND sender=? AND seq<? AND status=? "
                            "ORDER BY received_at, rowid LIMIT 1", (tenant, sender, next_seq, PENDING)).fetchone()
            late = row is not None
            if row is None:
                row = c.execute("SELECT * FROM events WHERE tenant=? AND sender=? AND seq=? AND status=?",
                                (tenant, sender, next_seq, PENDING)).fetchone()
            if row is None:
                # Is there a gap that has waited too long?
                oldest = c.execute("SELECT MIN(seq) AS s, MIN(received_at) AS t FROM events "
                                   "WHERE tenant=? AND sender=? AND status=? AND seq>?",
                                   (tenant, sender, PENDING, next_seq)).fetchone()
                if oldest["s"] is not None and self.clock() - oldest["t"] >= self.hold_seconds:
                    c.execute("UPDATE conversations SET next_seq=? WHERE tenant=? AND sender=?",
                              (oldest["s"], tenant, sender))
                    c.execute("INSERT INTO gaps VALUES (?,?,?,?,?)",
                              (tenant, sender, next_seq, oldest["s"], self.clock()))
                    continue
                return ran
            c.execute("UPDATE events SET status=? WHERE event_id=?", (PROCESSING, row["event_id"]))
            event = {"event_id": row["event_id"], "tenant": row["tenant"], "from": row["sender"],
                     "seq": row["seq"], "sent_at": row["sent_at"], "text": row["text"], "late": late,
                     "attachments": json.loads(row["attachments"]) if row["attachments"] else []}
            try:
                result, status = self.handler(event), DONE
            except Exception as e:  # noqa: BLE001  fail safe, never crash the pipeline
                result, status = _fallback(f"handler_error:{type(e).__name__}"), FAILED
            c.execute("BEGIN IMMEDIATE")
            c.execute("UPDATE events SET status=?, result_json=?, done_at=? WHERE event_id=?",
                      (status, json.dumps(result, ensure_ascii=False), self.clock(), row["event_id"]))
            if not late:
                c.execute("UPDATE conversations SET next_seq=? WHERE tenant=? AND sender=?",
                          (row["seq"] + 1, tenant, sender))
            c.execute("COMMIT")
            ran.append(row["event_id"])

    def _response(self, c, event_id: str, duplicate: bool = False) -> dict:
        row = self._row(c, event_id)
        out = {"event_id": event_id, "status": row["status"], "duplicate": duplicate}
        if row["status"] in (DONE, FAILED, IGNORED):
            out.update(json.loads(row["result_json"]))
        else:
            conv = c.execute("SELECT next_seq FROM conversations WHERE tenant=? AND sender=?",
                             (row["tenant"], row["sender"])).fetchone()
            out.update({"status": "held", "waiting_for_seq": conv["next_seq"],
                        "note": "An earlier message from this customer has not arrived yet. "
                                "This one will be handled right after it."})
        return out
