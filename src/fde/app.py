"""HTTP layer. POST /webhook takes one line of events.jsonl.

Status codes: 200 handled (or an exact repeat of a handled event), 202 held for an
earlier message, 409 event_id reused with different content, 422 invalid event.
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from fde.cleaning import clean_orders
from fde.events import EventConflict, EventPipeline, InvalidEvent
from fde.handler import make_handler


def create_app(db_path: str | None = None, orders_csv: str | None = None,
               hold_seconds: float | None = None) -> FastAPI:
    db_path = db_path or os.environ.get("FDE_DB", "build/fde.db")
    orders_csv = orders_csv or os.environ["FDE_ORDERS_CSV"]
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        orders = clean_orders(orders_csv)
        kw = {} if hold_seconds is None else {"hold_seconds": hold_seconds}
        app.state.pipeline = EventPipeline(db_path, make_handler(orders), **kw)
        app.state.orders_loaded = len(orders.orders)
        yield

    app = FastAPI(title="FDE support agent", lifespan=lifespan)

    @app.get("/health")
    def health(request: Request):
        return {"ok": True, "orders_loaded": request.app.state.orders_loaded}

    @app.post("/webhook")
    async def webhook(request: Request):
        try:
            body = await request.json()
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
        resp = request.app.state.pipeline.get(event_id)
        if resp is None:
            raise HTTPException(404, "unknown event")
        return resp

    return app
