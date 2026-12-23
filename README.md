# FDE support agent (take-home)

First safe version of a multi-brand support agent. Work in progress.

## Run

    python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
    .venv/bin/python -m unittest discover -s tests
    FDE_ORDERS_CSV=path/to/orders.csv .venv/bin/uvicorn fde.app:create_app --factory --port 8000

Clean the order export and print the report:

    PYTHONPATH=src python3 -m fde.clean path/to/orders.csv --out build

## What exists

1. `fde.cleaning`: order export cleaning, keyed by (tenant, order_id).
2. `fde.events`: durable event intake. Dedupe by event_id, per-customer ordering by seq,
   hold and release of early messages, crash recovery.
3. `fde.app`: `POST /webhook`, `GET /events/{id}`, `GET /health`.
4. `fde.handler`: placeholder. Replies with a stub and never changes anything.
5. `fde.ledger` and `fde.payments`: the refund ledger and the payment client. One live refund per
   order (database-enforced), human approval above BDT 2,000, a fixed idempotency key written before
   any provider call, timeouts treated as unknown and reconciled, crash recovery, full audit trail.
   Soak test against the client's mock: `FDE_MOCK_PAYMENTS=path/to/mock_payments.py` (skipped if absent).
6. `fde.approvals`: approver API and page for refunds above BDT 2,000. Per-approver keys with optional
   brand limits, fails closed when not configured, one compare-and-set decision, name taken from the key.
   Open `/approver` in a browser, or use `GET /approvals`, `POST /approvals/{id}/approve|reject`.

## Configuration

| Variable | Meaning |
|---|---|
| `FDE_ORDERS_CSV` | path to the orders export (required) |
| `FDE_DB` | SQLite file (default `build/fde.db`) |
| `FDE_PAYMENTS_URL` | base URL of the payment provider. Refunds and the approver API are off without it |
| `FDE_APPROVER_KEYS` | `name:key[:brand+brand],...` keys of at least 16 characters. Approver API is off without it |
| `FDE_WORKER` | `1` (default) runs the background refund sender |
