# Architecture: 200 brands, 1 million messages a day

This is the design for growth. The running prototype is one process on SQLite with the same rules. 1M messages a day is about 12 a second on average and perhaps 120 at a sale peak, so the hard parts are isolation, ordering and money.

## Diagram

```
 WhatsApp / Messenger / SMS
            |  webhook
            v
 +---------------------+      +--------------------------+
 | Edge: stateless API |----->| Intake table (Postgres)  |  1. verify brand + signature
 | (N small containers)|      | event_id UNIQUE          |  2. insert event (dedupe)
 +---------------------+      +------------+-------------+  3. enqueue, return 200
                                           |
                                           v
                      +--------------------------------------+
                      | Ordered queue (SQS FIFO)             |
                      | group id = brand + customer phone    |
                      | dedupe id = event_id                 |
                      +------------------+-------------------+
                                         |
                                         v
        +-----------------------------------------------------+
        | Agent workers (autoscaled)                          |
        |  scope -> guards -> READ (small model, 8 s limit,   |
        |  rules fallback) -> DECIDE (code + policy version)  |
        |  -> fixed reply template -> audit row               |
        +-----+---------------------+------------------+------+
              |                     |                  |
              v                     v                  v
   +----------------+   +-----------------------+   +-----------------+
   | Postgres       |   | Refund ledger         |   | Human queue     |
   | orders, cases, |   | one live refund per   |   | cases, approver |
   | decisions,     |   | (brand, order);       |   | page, per-brand |
   | policy versions|   | idempotency key first |   | keys            |
   | (RLS by brand) |   +----------+------------+   +-----------------+
   +----------------+              |
                                   v
                    Refund sender (own worker pool)
                    claim -> call provider with key -> reconcile on doubt
                                   |
                                   v
                           Payment provider
```

## Data isolation

1. One shared Postgres. Every table carries `tenant_id` and row level security is on, so a query bug returns nothing instead of another brand's data.
2. Identity is `(tenant, phone)`, because order ids repeat across brands. The agent loads only that customer's orders before the model runs, so no prompt can reach data that was never loaded.
3. The model reads a message into a fixed record and never writes a reply, so it cannot repeat private data.
4. Per-brand approver keys (another brand's refund returns 404), rate limits and model budgets, so one brand's spike cannot starve the others.

## Queues and ordering

1. The edge inserts the event into Postgres (unique on `event_id`) and then enqueues, so a repeat delivery stops at the insert.
2. SQS FIFO with group id `brand+phone` gives strict order per customer and full parallelism across customers. A gap in `seq` is held briefly, then skipped and logged.
3. The visibility timeout is longer than the worst case (model call 8 s, payment call 15 s) and workers extend it. Consumers are idempotent: a stored decision for an `event_id` is returned, never redone. This fixes the incident's second cause.
4. Refunds leave the agent path. A separate sender pool claims ledger rows with a lease, sends with a stored idempotency key, and reconciles with the provider's list after any timeout.

## Model choice and monthly cost

1. A small model (Haiku class) reads the message, with `effort: low` and structured output. Rules do the same job when the model is down or slow, and the decision records the drop in quality.
2. Measured live: about 1,170 input and 55 output tokens, USD 0.00013 a message (65 case evaluation: 78 messages, USD 0.0104, median 0.86 s). At 1M a day that is about USD 4,000 a month, 37 times under the USD 0.005 limit. Code enforces the limit: capped output, and a rolling average and daily cap that switch to rules.
3. Postgres Multi-AZ (about USD 400), 4 to 8 containers (about USD 300), queue and logs (about USD 200): roughly USD 5,000 a month in total, before payment fees.

## Monitoring

1. Per brand: volume, latency p50 and p95, handover rate, model failure rate, degraded share, cost per message.
2. Money: approvals waiting and their age, refunds stuck in `sending` or `needs_review` over 5 minutes, and a reconciliation against the provider every 15 minutes. Two provider refunds for one order is a critical alert (shown on the dashboard in the build; paging is the next step).
3. Quality: the evaluation set runs nightly on the live model and alerts on a drop.
4. Every decision stores the policy version, model, tokens and decider, so any reply can be explained later.

## Rollback

1. Images are tagged by commit. The pipeline tests, runs the evaluation gate, deploys, waits for health, and restores the previous image on failure. These deploy steps run only once the cloud account is set up in the repository, and they have not run yet. The demo server is deployed with `deploy/lightsail.sh ship`, which refuses uncommitted code and runs the same gate.
2. Policies are versioned rows with an effective date, so a bad policy is undone by adding a newer version, with no deploy.
3. Schema changes are additive first, so old and new code run together during a release.

## The two choices I am least sure about

1. Shared database with row level security, not one per brand. It is cheap and simple, but one wrong tenant setting or one noisy brand affects everyone. I would start shared, add a cross-tenant test to CI, and move large or regulated brands to their own database later.
2. A small model plus rules for Banglish and Bangla. Code makes every decision, which contains the risk, but I have not measured how often a small model misreads romanised Bangla in real traffic. If it is often wrong, staff time goes up. The nightly evaluation on real samples decides whether to move those messages up one model size.
