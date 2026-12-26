# Architecture: 200 brands, 1 million messages a day

Scale in numbers: 1M messages a day is about 12 a second on average and perhaps 120 a second at a sale peak. Refunds are a small share of that. The hard parts are isolation, ordering and money, not raw throughput.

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

1. One shared Postgres. Every table carries `tenant_id`. Row level security is on, and the application role can only see rows for the tenant set in the transaction. A bug in a query returns nothing instead of another brand's data.
2. Identity is `(tenant, phone)`. Order ids repeat across brands, so every lookup and every key includes the tenant. The agent loads only that customer's orders before the model sees anything, so no prompt can ask for data that was never loaded.
3. The model reads a message into a fixed record. It never writes a reply, so it cannot repeat private data in free text.
4. Per-brand approver keys. An approver for one brand gets a 404 for another brand's refund.
5. Per-brand rate limits and a per-brand model budget, so one brand's spike or attack cannot starve the others.

## Queues and ordering

1. The edge writes the event to Postgres (unique on `event_id`) and then enqueues. A repeat delivery is stopped at the insert.
2. SQS FIFO with message group id `brand+phone` gives strict order per customer and full parallelism across customers. Dedupe id is `event_id`. A gap in `seq` is held briefly and then skipped and logged, as in the prototype.
3. Visibility timeout is longer than the worst case (model deadline 8 s, tools 10 s) and workers extend it. Consumers are idempotent: a stored decision for an `event_id` is returned, never redone. This is the fix for the incident's second cause.
4. Refunds leave the agent path. The agent writes a ledger row and returns. A separate sender pool claims rows with a lease, sends them with a stored idempotency key, and reconciles with the provider's refund list after any timeout.

## Model choice and monthly cost

1. A small, fast model (Haiku class) for reading the message, with `effort: low` and structured output. Rules cover the same task when the model is down, slow or refuses, and the quality drop is recorded on the decision.
2. Measured with the live model: about 1,170 input and 55 output tokens per message, which costs about USD 0.00013 a message (the 65 case live evaluation sent 78 messages for USD 0.0104 in total, median latency 0.86 s). At 1M messages a day that is roughly **USD 4,000 a month** if every message calls the model, and 37 times under the USD 0.005 limit. The service enforces the limit in code: output is capped, a rolling average and a daily spend cap switch the model off and let the rules reader answer, and `/metrics` reports the real average from the stored decisions. Rules-first handling of clear messages, and caching the fixed prompt, would cut the bill.
3. Infrastructure at this size: Postgres (Multi-AZ, about USD 400), 4 to 8 small containers (about USD 300), queue and logs (about USD 200). Roughly **USD 5,000 a month** all in, before the payment provider's own fees.

## Monitoring

1. Per brand: messages, reply latency p50 and p95, handover rate, model failure rate, degraded-mode share, cost per message.
2. Money: pending approvals and their age, refunds in `sending` or `needs_review` older than 5 minutes, and a daily reconciliation of our ledger against the provider. Any order with two provider refunds pages someone at once. (In the built service this is a critical alert on the dashboard, and the worker runs the reconciliation every 15 minutes. Paging is the next step.)
3. Quality: the evaluation set runs nightly against the live model, and a drop in pass rate alerts.
4. Every decision row stores the policy version, the model and its tokens, and who decided, so any reply can be explained after the fact.

## Rollback

1. Images are tagged by commit. The release pipeline runs the tests and the evaluation gate, builds, deploys, waits for health, and restores the previous image on failure. A manual rollback is one command. On the live demo server (Lightsail) the same steps run from `deploy/lightsail.sh ship`, which refuses uncommitted code and runs the tests first, or from a GitHub Actions job once the SSH key is added as a secret. The server itself is defined in `deploy/lightsail.cloudformation.yaml`.
2. Policies are versioned rows with an effective date. A bad policy is rolled back by adding a newer version, with no deploy.
3. Schema changes are additive first, and the old and new code both run during a release.

## The two choices I am least sure about

1. **Shared database with row level security, instead of a database per brand.** It is cheap and simple to run, but one mistake in the tenant setting, one missing policy, or one noisy brand affects everyone. A per-brand database is safer for a client with strict data rules and costs more to run at 200 brands. I would start shared, add a cross-tenant test to CI, and move large or regulated brands to their own database later.
2. **A small model plus rules for reading Banglish and Bangla.** I chose it for cost and speed, and the design contains the risk because code makes every decision. What I have not measured is how often a small model misreads romanised Bangla in real traffic. If it is often wrong, many messages end as "please clarify" or a handover, which costs staff time. The nightly evaluation on real samples decides whether to move up one model size for those messages only.
