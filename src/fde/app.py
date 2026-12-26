"""HTTP layer. POST /webhook takes one line of events.jsonl.

Status codes: 200 handled (or an exact repeat of a handled event), 202 held for an
earlier message, 409 event_id reused with different content, 422 invalid event.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import threading
import time
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from fde.approvals import _approver, build_router, parse_approver_keys
from fde.cleaning import clean_orders
from fde.dashboard import build_dashboard_router
from fde.demo import Demo, DemoLedger, Limiter, NoPayments, _client, build_router as build_demo_router
from fde.events import EventConflict, EventPipeline, InvalidEvent
from fde.agent import SupportAgent
from fde.ledger import RefundLedger
from fde.payments import PaymentClient
from fde.policy import PolicyStore
from fde.state import Store
from fde.understand import CostGuard, ModelReader, Reader
from fde.vision import PhotoChecker

log = logging.getLogger("fde")


def create_app(db_path: str | None = None, orders_csv: str | None = None,
               hold_seconds: float | None = None, payments_url: str | None = None,
               approver_keys: str | None = None, start_worker: bool | None = None,
               policy_dir: str | None = None, reader: Reader | None = None) -> FastAPI:
    db_path = db_path or os.environ.get("FDE_DB", "build/fde.db")
    orders_csv = orders_csv or os.environ["FDE_ORDERS_CSV"]
    payments_url = payments_url or os.environ.get("FDE_PAYMENTS_URL")
    keys = parse_approver_keys(approver_keys if approver_keys is not None else os.environ.get("FDE_APPROVER_KEYS"))
    policy_dir = policy_dir or os.environ.get("FDE_POLICY_DIR") or str(Path(__file__).resolve().parents[2] / "policies")
    if start_worker is None:
        start_worker = os.environ.get("FDE_WORKER", "1") == "1"
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        orders = clean_orders(orders_csv)
        kw = {} if hold_seconds is None else {"hold_seconds": hold_seconds}
        ledger = (RefundLedger(db_path, PaymentClient(payments_url),
                               lease_seconds=float(os.environ.get("FDE_LEASE_SECONDS", "60")))
                  if payments_url else None)
        store = Store(db_path)
        # No API key means ModelReader has no client: the rules reader carries every message.
        the_reader = reader or Reader(ModelReader(
            model=os.environ.get("FDE_MODEL", "claude-haiku-5-5"),
            guard=CostGuard(max_avg=float(os.environ.get("FDE_MAX_AVG_COST_USD", "0.005")),
                            daily_usd=float(os.environ.get("FDE_DAILY_BUDGET_USD", "10")))))
        # Photo check for damaged-item claims: advisory only, shares the model cost guard, off with FDE_VISION=0.
        mr = the_reader.model
        photo = (PhotoChecker(model=os.environ.get("FDE_VISION_MODEL", "claude-haiku-5-5"), guard=mr.guard)
                 if mr is not None and os.environ.get("FDE_VISION", "1") == "1" else None)
        agent = SupportAgent(orders, store, PolicyStore(policy_dir), the_reader, ledger, photo_checker=photo)
        app.state.pipeline = EventPipeline(db_path, agent.handle, **kw)
        if os.environ.get("FDE_DEMO", "1") == "1":
            # The demo has its own database and a ledger that cannot pay: it can never move money or touch real state.
            demo_db = os.environ.get("FDE_DEMO_DB") or (db_path + ".demo")
            demo_store = Store(demo_db)
            demo_agent = SupportAgent(orders, demo_store, PolicyStore(policy_dir), the_reader,
                                      DemoLedger(demo_db, NoPayments()), photo_checker=photo)
            app.state.demo = Demo(EventPipeline(demo_db, demo_agent.handle, **kw), demo_db)
        app.state.agent = agent
        app.state.store = store
        app.state.orders_loaded = len(orders.orders)
        app.state.orders = orders
        app.state.approver_keys = keys
        app.state.ledger = ledger
        stop = threading.Event()
        worker = None
        if start_worker:
            reconcile_every = float(os.environ.get("FDE_RECONCILE_SECONDS", "900"))

            def loop():
                next_reconcile = 0.0                   # first pass right after start-up
                while not stop.is_set():
                    try:
                        if app.state.ledger is not None:
                            app.state.ledger.process_due()
                            if time.monotonic() >= next_reconcile:
                                next_reconcile = time.monotonic() + reconcile_every
                                for p in app.state.ledger.reconcile_and_record():
                                    log.error("reconcile mismatch: %s", p)
                        app.state.pipeline.sweep()       # release held messages without waiting for the customer
                    except Exception:  # noqa: BLE001  the worker must never die
                        log.exception("background worker error")
                    stop.wait(1.0)
            worker = threading.Thread(target=loop, name="refund-worker", daemon=True)
            worker.start()
        yield
        stop.set()
        if worker:
            worker.join(timeout=5)

    app = FastAPI(title="FDE support agent", lifespan=lifespan)
    app.include_router(build_router())
    app.include_router(build_demo_router())
    app.include_router(build_dashboard_router())

    @app.get("/health")
    def health(request: Request):
        return {"ok": True, "orders_loaded": request.app.state.orders_loaded}

    # Two optional guards on the webhook. Both are off for a plain local run, so HR's sample lines post as they are.
    #   FDE_WEBHOOK_SECRET  the sender signs the raw body: header X-FDE-Signature: sha256=<hex HMAC-SHA256>
    #   FDE_WEBHOOK_RATE    most requests per minute from one address (default 600, 0 turns it off)
    webhook_secret = os.environ.get("FDE_WEBHOOK_SECRET", "")
    webhook_rate = int(os.environ.get("FDE_WEBHOOK_RATE", "600"))
    webhook_limiter = Limiter(window=60.0)

    @app.post("/webhook")
    async def webhook(request: Request):
        if webhook_rate and not webhook_limiter.allow("webhook:" + _client(request), webhook_rate):
            return JSONResponse({"error": "rate limited"}, status_code=429, headers={"Retry-After": "60"})
        raw = await request.body()
        if webhook_secret:
            want = "sha256=" + hmac.new(webhook_secret.encode(), raw, hashlib.sha256).hexdigest()
            if not hmac.compare_digest(request.headers.get("x-fde-signature", ""), want):
                return JSONResponse({"error": "missing or wrong signature"}, status_code=401)
        try:
            body = json.loads(raw)
        except ValueError:
            return JSONResponse({"error": "body must be JSON"}, status_code=422)
        try:
            # The pipeline does blocking database work, so keep it off the event loop.
            resp = await run_in_threadpool(request.app.state.pipeline.ingest, body)
        except InvalidEvent as e:
            return JSONResponse({"error": str(e)}, status_code=422)
        except EventConflict as e:
            return JSONResponse({"error": str(e)}, status_code=409)
        return JSONResponse(resp, status_code=202 if resp["status"] == "held" else 200)

    @app.get("/events/{event_id}")
    def get_event(event_id: str, request: Request):
        # The reply holds a customer's order details, so reading it needs an approver key for that brand.
        who = _approver(request)
        pipeline = request.app.state.pipeline
        resp = pipeline.get(event_id)
        if resp is None or pipeline.tenant_of(event_id) not in who.brands:
            raise HTTPException(404, "unknown event")
        return resp

    return app
