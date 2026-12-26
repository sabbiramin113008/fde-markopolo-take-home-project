"""Public demo: a landing page and a chat endpoint for the invented demo customers.

The demo runs on its OWN database and has no payment ledger, so a visitor's cancel or address
change can never touch the main service's state, and no demo message can move money. A refund
request in the demo ends in a photo claim or a handover, like the real flow, but pays nothing.
Only the listed demo phone numbers are accepted. Requests are rate limited per client address.
"""
from __future__ import annotations

import base64
import sqlite3
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from fde.events import EventPipeline
from fde.ledger import RefundLedger
from fde.payments import PaymentUnavailable
from fde.landing import CSP, PAGE
from fde.sample_photo import JPEG as SAMPLE_JPEG, MEDIA_TYPE as SAMPLE_TYPE

class NoPayments:
    """The demo's payment client. It refuses every call, so the demo can never pay anyone."""
    def refund(self, *a, **kw):
        raise PaymentUnavailable("the demo cannot pay")

    def list_refunds(self, *a, **kw):
        raise PaymentUnavailable("the demo cannot pay")


class DemoLedger(RefundLedger):
    """Records refund requests so the demo can show them, but every one waits for a person.
    There is no worker and no approver page on this ledger, so nothing is ever sent."""
    def request(self, *a, **kw):
        kw["require_approval"] = True
        return super().request(*a, **kw)


# brand -> persona -> sender. Numbers are invented and match the demo order data.
PERSONAS = {
    "aurora": {"customer": "+8801711000001", "stranger": "+8801799999999"},
    "bytekart": {"customer": "+8801711000003", "stranger": "+8801799999999"},
    "greenleaf": {"customer": "+8801711000001", "stranger": "+8801799999999"},
}
MAX_TEXT = 500
MAX_PHOTO_B64 = 1_400_000            # about 1 MB of image; the page shrinks photos before sending
PHOTO_TYPES = ("image/jpeg", "image/png", "image/webp", "image/gif")
CHAT_LIMIT, RESET_LIMIT, WINDOW = 30, 3, 600.0
DHAKA = timezone(timedelta(hours=6))


class Limiter:
    def __init__(self, clock=time.monotonic, window: float = WINDOW):
        self.clock, self.window, self.hits, self.lock = clock, window, defaultdict(deque), threading.Lock()

    def allow(self, key: str, limit: int) -> bool:
        now = self.clock()
        with self.lock:
            q = self.hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True


class Demo:
    def __init__(self, pipeline: EventPipeline, db_path: str):
        self.pipeline, self.db_path, self.limiter = pipeline, db_path, Limiter()
        self._locks: dict[tuple[str, str], threading.Lock] = defaultdict(threading.Lock)

    def next_seq(self, tenant: str, sender: str) -> int:
        with self.pipeline._db() as c:  # noqa: SLF001
            r = c.execute("SELECT next_seq FROM conversations WHERE tenant=? AND sender=?", (tenant, sender)).fetchone()
        return r["next_seq"] if r else 1

    def chat(self, tenant: str, persona: str, text: str, photo: dict | None = None) -> dict:
        sender = PERSONAS[tenant][persona]
        with self._locks[(tenant, sender)]:                     # one message at a time per demo customer
            ev = {"event_id": f"web-{uuid.uuid4().hex[:12]}", "tenant": tenant, "from": sender,
                  "seq": self.next_seq(tenant, sender), "sent_at": datetime.now(DHAKA).isoformat(timespec="seconds"),
                  "text": text}
            if photo:
                ev["attachments"] = [{"type": "image", "data": photo["data"], "media_type": photo["media_type"]}]
            return self.pipeline.ingest(ev)

    def reset(self) -> None:
        with sqlite3.connect(self.db_path, timeout=30) as c:
            for t in ("events", "gaps", "conversations", "order_overrides", "cases", "claims", "decisions",
                      "refund_audit", "refunds"):
                c.execute(f"DELETE FROM {t}")                   # noqa: S608  fixed table names


def _photo(raw) -> dict | None:
    """Validate the optional photo from the page. Returns None for no photo, raises ValueError for a bad one."""
    if raw is None:
        return None
    if not isinstance(raw, dict) or raw.get("media_type") not in PHOTO_TYPES or not isinstance(raw.get("data"), str):
        raise ValueError("bad photo")
    data = raw["data"]
    if not data or len(data) > MAX_PHOTO_B64:
        raise ValueError("bad photo")
    try:
        base64.b64decode(data, validate=True)
    except ValueError:
        raise ValueError("bad photo") from None
    return {"media_type": raw["media_type"], "data": data}


def _client(request: Request) -> str:
    # Behind Caddy the real address is the first X-Forwarded-For entry. Only trust it from the proxy.
    fwd = request.headers.get("x-forwarded-for")
    return (fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?"))


def build_router() -> APIRouter:
    r = APIRouter()

    @r.get("/", include_in_schema=False)
    def landing():
        return HTMLResponse(PAGE, headers={"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff",
                                           "Referrer-Policy": "no-referrer"})

    @r.post("/demo/chat", include_in_schema=False)
    async def chat(request: Request):
        demo: Demo | None = getattr(request.app.state, "demo", None)
        if demo is None:
            return JSONResponse({"error": "demo is not enabled"}, status_code=404)
        if not demo.limiter.allow("chat:" + _client(request), CHAT_LIMIT):
            return JSONResponse({"error": "rate limited"}, status_code=429)
        try:
            body = await request.json()
            tenant, persona, text = body["tenant"], body.get("persona", "customer"), body["text"]
        except (ValueError, KeyError, TypeError):
            return JSONResponse({"error": "tenant and text are required"}, status_code=422)
        try:
            photo = _photo(body.get("photo"))
        except ValueError:
            return JSONResponse({"error": "That photo could not be used. Try a JPEG or PNG under 1 MB."}, status_code=422)
        if tenant not in PERSONAS or persona not in ("customer", "stranger") or not isinstance(text, str) \
                or not text.strip() or len(text) > MAX_TEXT:
            return JSONResponse({"error": "invalid input"}, status_code=422)
        resp = await run_in_threadpool(demo.chat, tenant, persona, text.strip(), photo)
        return resp

    @r.get("/demo/sample-photo.jpg", include_in_schema=False)
    def sample_photo():
        return Response(SAMPLE_JPEG, media_type=SAMPLE_TYPE, headers={"Cache-Control": "public, max-age=86400",
                                                                      "X-Content-Type-Options": "nosniff"})

    @r.post("/demo/reset", include_in_schema=False)
    async def reset(request: Request):
        demo: Demo | None = getattr(request.app.state, "demo", None)
        if demo is None:
            return JSONResponse({"error": "demo is not enabled"}, status_code=404)
        if not demo.limiter.allow("reset:" + _client(request), RESET_LIMIT):
            return JSONResponse({"error": "rate limited"}, status_code=429)
        await run_in_threadpool(demo.reset)
        return {"ok": True}

    return r
