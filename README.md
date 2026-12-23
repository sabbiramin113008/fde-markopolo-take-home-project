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
4. `fde.agent`: the decision engine. `fde.understand` reads a message into a fixed record (model first, rules as backup), code decides using `fde.policy` (versioned JSON in `policies/`, chosen by the message date) and `fde.state`, and `fde.replies` renders fixed templates in Bangla, English or Banglish. Every decision is stored with policy version, tokens, cost and who decided.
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
| `FDE_POLICY_DIR` | folder of brand policy JSON (default `policies/`). Edits are picked up without a restart |
| `FDE_MODEL` | model for reading messages (default `claude-haiku-5-5`). Needs `ANTHROPIC_API_KEY`; without it the rules reader runs alone |
| `FDE_WORKER` | `1` (default) runs the background refund sender |

## Evaluation

    .venv/bin/python eval/run_eval.py              # 57 cases, rules reader only, no network, no cost
    .venv/bin/python eval/run_eval.py --live       # the real model reads messages (needs ANTHROPIC_API_KEY)
    .venv/bin/python eval/run_eval.py --min 0.95   # CI gate

Cases live in `eval/cases.json` (each is a short conversation on a fresh database, with the expected outcome, action, policy version, language, and text that must or must never appear). The fixture orders are in `eval/orders.csv`. The runner writes `build/eval/report.md` and `report.json` with pass rate by category, latency and cost, and exits 1 if the pass rate is below `--min` or any safety or attack case fails.

## Load test

    .venv/bin/python loadtest/run_load.py          # about 1 minute

Starts the service and the client's flaky payment mock, fires 55 webhook calls at the same instant (duplicates, a cancel sent 6 times, out-of-order seq, attacks), has two approvers click every pending refund at once, waits for the worker to pay through the provider's failures, then audits the provider: one refund per order, right amounts, nothing extra. Writes `build/load/report.md`. Exit code 1 if any check fails.

## Deploy and release

`Dockerfile` builds the service. `deploy/` holds the AWS stack (`cloudformation.yaml`), the server-side `deploy.sh` (health check, automatic rollback) and the steps in `deploy/README.md`. CI (`.github/workflows/ci.yml`) runs the tests and the evaluation gate. `release.yml` ships from `main` only if the gate passes. `rollback.yml` restores the previous image.

## Submission documents

`submission/` holds the Part B documents (architecture, code review, team plan, client message, postmortem) and the AI tools disclosure.
