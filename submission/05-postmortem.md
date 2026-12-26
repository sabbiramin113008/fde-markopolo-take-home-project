# Postmortem: customers refunded twice, 18 December

**Summary.** Between 02:00 and 02:27 (+06:00) the old refund worker processed 60 refunds. **12 orders were paid twice. The extra money paid is BDT 16,510.** The other 48 were paid once. Finance found it, not monitoring. No customer data was exposed.

**Source and limits.** This comes from `incident/report.txt` and `worker.log` (339 lines, two workers). The orders (ORD-3000 to ORD-3059) are not in the current order export, so customer names and brands are not known and the duplicates are confirmed from our side only. The provider's own records should be checked before money is reclaimed.

## Which orders, how much

| Cause | Orders | Extra paid (BDT) |
|---|---|---|
| A. Client timeout, then retry | ORD-3004 (820), 3013 (1,600), 3022 (1,450), 3031 (1,900), 3040 (820), 3049 (820), 3058 (1,450) | 8,860 |
| B. Queue redelivery, slow first worker pays too | ORD-3007 (1,900), 3020 (1,600), 3033 (1,900), 3046 (1,600), 3059 (650) | 7,650 |
| **Total** | **12 orders** | **16,510** |

## Timeline

1. 02:02:41 first read timeout (ORD-3004). The worker retries and both requests pay.
2. 02:04:08 message m507 is received by worker 1, whose model call takes 41 seconds. At 02:04:41 worker 2 receives the same message, finishes in 2 seconds and pays. Worker 1 then finishes and pays again.
3. 02:27:38 the last duplicate (ORD-3059).
4. 18 Dec, later: finance reports it.

## Root causes (all of them)

1. **No idempotency key.** The provider supports one. Without it, a retry is a new refund.
2. **A timeout was treated as a failure.** The client waits 5 seconds. The provider finishes slow requests after about 8 seconds and completes them. The retry paid money that had already moved. Nothing asked the provider afterwards.
3. **Visibility timeout (30 s) shorter than the slowest job (41 s).** Nothing extended it, so the queue correctly gave the message to a second worker.
4. **The consumer was not idempotent.** The slow worker paid without checking whether the order was already refunded, and acknowledged only after paying.
5. **No deadline on the model call.** One call ran 41 seconds.
6. **No refund record or uniqueness rule.** The database accepted two refunds for one order.
7. **No reconciliation** against the provider's list.
8. **No alert** on a second refund for one order.
9. **The limit was the only control.** Every amount was under BDT 2,000, so no human saw any of them. A spend limit does not stop duplicates.

## Immediate fix (done or to do now)

1. Pause automatic refunds, or route them all to a person, until the permanent fix is live.
2. Ask the provider for refunds on the 12 orders, confirm two each, and recover or credit BDT 16,510. Tell finance the total.
3. Send an idempotency key on every call, check for an existing refund before paying, raise the visibility timeout above the slowest job, and add a model deadline.

## The change that stops it happening again

This is built in the new service and was tested against a provider that fails and answers late on purpose.

1. **A refund ledger.** One record per refund, written before any call, with a rule of one live refund per brand and order.
2. **A stored idempotency key** on that record, sent on every attempt, including after a crash.
3. **A timeout means unknown.** The worker asks the provider or retries with the same key. It never makes a new key.
4. **Idempotent processing.** A decision stored for a message is returned, never redone. Workers claim a refund with a lease and a token, so a slow or stale worker cannot overwrite the new owner.
5. **Deadlines and a fallback** on the model call, so processing time is bounded.
6. **Tests of both incident patterns.** CI runs a retry after a timeout and a duplicate delivery with a slow first worker against a fake provider that answers after the caller gave up. HR's real mock is not in the repository, so the runs against it are local: a 100 refund test, the load test (`submission/08`) and a crash test that kills the service with SIGKILL mid-refund (`submission/12`). Result in all: one refund per order, no double payment.
7. **Reconciliation and an alert.** At start-up and every 15 minutes the worker compares the ledger with the provider's list. A second refund for one order, or a paid refund the provider does not know, goes to the audit trail and shows as a critical alert on the dashboard. Paging a person (email or chat) is not built yet.

## Lessons

A timeout is not a failure. At-least-once delivery needs handlers that tolerate repeats. A spend limit is not duplicate protection.
