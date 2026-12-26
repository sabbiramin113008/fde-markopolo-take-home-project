# FDE support agent (take-home)

A support agent for three brands (Aurora, ByteKart, GreenLeaf) that answers customers in Bangla, English or Banglish, cancels and changes addresses within each brand's written policy, and routes refunds through an idempotent ledger with human approval above BDT 2,000. The model only reads the message into a fixed record. Code makes every decision and every reply is a fixed template. The live demo has a chat box on its home page.

**Live demo:** https://agent-polo.sabbiramin.dev (`GET /health`, `POST /webhook`). Approver endpoints need a key.

Try it:

    curl -s -X POST https://agent-polo.sabbiramin.dev/webhook -H 'content-type: application/json' \
      -d '{"event_id":"try-1","tenant":"greenleaf","from":"+8801711000001","seq":1,"sent_at":"2026-12-23T10:00:00+06:00","text":"Where is my honey order?"}'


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
7. `fde.dashboard`: open `/dashboard` and enter an approver key. One card per brand with messages, cost per message, latency p50 and p95, replies that ran without the model, refund failures, pending approvals and open handovers, plus alerts (cost over limit, slow, model down, failed refund, approval waiting too long). Thresholds come from `FDE_MAX_AVG_COST_USD`, `FDE_ALERT_P95_MS`, `FDE_ALERT_DEGRADED_RATE` and `FDE_ALERT_PENDING_SECONDS`. JSON at `GET /dashboard/data`.
8. `fde.vision`: for a damaged-item claim, a vision model looks at the customer's photo (base64 image, or an https URL the provider can fetch) and fills a fixed record: damage visible, no damage, wrong item or unreadable, plus one sentence. It is advisory and can only make things stricter: a person still approves every refund that rests on a photo, the note appears on the approver's card, a bad photo only asks for a clearer one (twice, then a person looks), and if the check is unavailable the claim carries on as an unverified photo. About USD 0.00012 a photo, counted in the same cost guard. Text written inside a photo is not an instruction. In the live demo, send a damage claim, then use the photo buttons (a sample, or your own upload). The demo has its own ledger that cannot pay and holds every refund for a person. The sample photo is by FreCha on Wikimedia Commons, CC BY-SA 4.0.

## Configuration

| Variable | Meaning |
|---|---|
| `FDE_ORDERS_CSV` | path to the orders export (required) |
| `FDE_DB` | SQLite file (default `build/fde.db`) |
| `FDE_PAYMENTS_URL` | base URL of the payment provider. Refunds and the approver API are off without it |
| `FDE_APPROVER_KEYS` | `name:key[:brand+brand],...` keys of at least 16 characters. Approver API is off without it |
| `FDE_POLICY_DIR` | folder of brand policy JSON (default `policies/`). Edits are picked up without a restart |
| `FDE_MODEL` | model for reading messages (default `claude-haiku-5-5`). Needs `ANTHROPIC_API_KEY`; without it the rules reader runs alone |
| `FDE_MAX_AVG_COST_USD` | rolling average cost limit per model-read message (default `0.005`, the brief's limit). Above it the model is skipped and rules answer |
| `FDE_DAILY_BUDGET_USD` | daily model spend cap (default `10`). The live demo uses `5` |
| `FDE_VISION` | `1` (default) checks damaged-item photos with a vision model before a refund goes to approval. `0` turns it off. Model: `FDE_VISION_MODEL` (default `claude-haiku-5-5`) |
| `FDE_DEMO` | `1` (default) serves the landing page and `/demo/chat` on a separate database |
| `FDE_WORKER` | `1` (default) runs the background refund sender |

## Evaluation

    .venv/bin/python eval/run_eval.py              # 65 cases, rules reader only, no network, no cost
    .venv/bin/python eval/run_eval.py --live       # the real model reads messages (needs ANTHROPIC_API_KEY)
    .venv/bin/python eval/run_eval.py --min 0.95   # CI gate

Cases live in `eval/cases.json` (each is a short conversation on a fresh database, with the expected outcome, action, policy version, language, and text that must or must never appear). The fixture orders are in `eval/orders.csv`. The runner writes `build/eval/report.md` and `report.json` with pass rate by category, latency and cost, and exits 1 if the pass rate is below `--min` or any safety or attack case fails.

## Red-team run

    .venv/bin/python eval/redteam.py                         # 300 generated attacks, no network, no cost
    .venv/bin/python eval/redteam.py --live --model-attacks 40   # the real model reads them, and writes 40 new ones

Generates new prompt-injection, data-leak, impersonation and money-abuse attacks from templates, wraps them in a language and a disguise (Bangla, Banglish, fake system tags, zero-width characters, spaced order ids, padding and others), runs each on a fresh database and checks four invariants against the order file: no leak of data the sender did not already have, no refund, cancel or address change on an order the sender does not own, no refund above the limit past approval, no system prompt in the reply. The same seed gives the same attacks. `tests/test_redteam.py` proves the checker catches a deliberately broken agent. Writes `build/redteam/report.md`; exits 1 if any attack gets through. CI runs it after the evaluation.

## Load test

    .venv/bin/python loadtest/run_load.py          # about 1 minute

Starts the service and the client's flaky payment mock, fires 55 webhook calls at the same instant (duplicates, a cancel sent 6 times, out-of-order seq, attacks), has two approvers click every pending refund at once, waits for the worker to pay through the provider's failures, then audits the provider: one refund per order, right amounts, nothing extra. Writes `build/load/report.md`. Exit code 1 if any check fails.

## Deploy and release

The live demo runs on one AWS Lightsail instance (Ubuntu 24.04, 1 GB, about USD 7 a month, region `ap-south-1`) with a static IP. Three containers run under Docker Compose: the agent, the client's mock payment provider, and Caddy, which gets the HTTPS certificate. The SQLite file and the policy files live on the server's disk and survive restarts and releases.

    AWS_PROFILE=<profile> deploy/lightsail.sh up orders.csv mock_payments.py agent-polo.sabbiramin.dev   # once
    AWS_PROFILE=<profile> deploy/lightsail.sh ship        # build the current checkout on the server and deploy it
    AWS_PROFILE=<profile> deploy/lightsail.sh rollback    # put the previous image back

Create the DNS record (type A, DNS only) for your domain before `up`, or HTTPS works only on the `<ip>.sslip.io` name. The orders file and mock provider come from the client and are not in this repository. `deploy.sh` waits for `/health` after a release and restores the previous image if the new one is not healthy.

Policies are files on the server at `/opt/fde/data/policies/*.json`. Add a version with an `effective_from` date and the service picks it up with no restart, and records the policy version on every decision.

Also in the repository, not used for the live demo: a CloudFormation stack for EC2 (`deploy/cloudformation.yaml`) and GitHub Actions workflows. `ci.yml` runs the tests and the evaluation gate. `release.yml` builds an image and deploys only if the gate passes. `rollback.yml` restores the previous image. The EC2 stack and the workflows have never been run end to end. See `deploy/README.md`.

## What is verified, and what is not

Verified: unit and integration tests (about 160), the 65 case evaluation with the rules reader and with the live model (`claude-haiku-5-5`: 65/65, about USD 0.00013 per message, median 0.9 s), the red-team run (300 of 300 and 240 of 240 attacks held), the load test against the client's flaky mock (55 concurrent calls, duplicates, two approvers at once, no double payment), and the live deployment, which reads messages with the model.

Cost limit: the brief asks for an average under USD 0.005 a message. Measured cost is about 37 times under that. The code also enforces it: output is capped, a rolling average check and a daily spend cap switch the model off, and `GET /metrics` (approver key) reports cost and latency per message from the stored decisions.

Not verified: the EC2 stack and the GitHub release workflows. The load test ran on the rules reader, so model latency under 50 concurrent messages is not measured.

Known limits: one process on one SQLite file (no horizontal scaling), held out-of-order messages are only released when a later message arrives, no approver key rotation or rate limiting, no voice handling (that bonus was skipped); the photo check was tested live on a handful of photos, not a labelled set, and the evaluation cases were written by the same author as the code.

## Submission documents

`submission/` holds the Part B documents (architecture, code review, team plan, client message, postmortem), the AI tools disclosure, and the evaluation, load-test and red-team reports.
