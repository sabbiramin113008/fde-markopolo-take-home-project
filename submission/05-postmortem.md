# Postmortem: customers refunded twice, 18 December

**Summary.** Between 02:00 and 02:27 (+06:00) the old refund worker processed 60 refunds. **12 orders were paid twice, BDT 16,510 extra.** The other 48 were paid once. Finance found it, not monitoring. No customer data was exposed.

**Source.** `incident/report.txt` and `worker.log`. The orders are not in the current export, so brands are unknown. Check the provider's records before reclaiming money.

## Which orders, how much

| Cause | Orders (extra paid, BDT) | Total |
|---|---|---|
| A. Client timeout, then retry | ORD-3004 (820), 3013 (1,600), 3022 (1,450), 3031 (1,900), 3040 (820), 3049 (820), 3058 (1,450) | 8,860 |
| B. Queue redelivery, slow first worker also pays | ORD-3007 (1,900), 3020 (1,600), 3033 (1,900), 3046 (1,600), 3059 (650) | 7,650 |
| **Total** | **12 orders** | **16,510** |

Timeline: 02:02:41 first read timeout (ORD-3004), and both requests pay. 02:04:08 worker 1 takes message m507 and its model call runs 41 s. At 02:04:41 worker 2 gets the same message, pays in 2 s, and worker 1 then pays again. Last duplicate 02:27:38 (ORD-3059).

## Root causes

1. **No idempotency key**, though the provider supports one, so a retry was a new refund.
2. **A timeout was treated as a failure.** The client waits 5 s and the provider completes slow requests after about 8 s. Nothing asked the provider afterwards.
3. **Visibility timeout (30 s) shorter than the slowest job (41 s)**, with no extension, so the queue rightly gave the message to a second worker.
4. **Consumer not idempotent.** It paid without checking for an earlier refund and acknowledged only after paying.
5. **No deadline on the model call.**
6. **No refund record or uniqueness rule**, so two refunds for one order were accepted.
7. **No reconciliation** against the provider's list, and **no alert** on a second refund.
8. **The BDT 2,000 limit was the only control.** Every amount was under it, so no human saw any. A spend limit does not stop duplicates.

## Immediate fix

1. Pause automatic refunds, or route all to a person, until the permanent fix is live.
2. Get the provider's refunds for the 12 orders, confirm two each, recover or credit BDT 16,510, and tell finance.
3. Send an idempotency key on every call, check for an existing refund first, raise the visibility timeout above the slowest job, and add a model deadline.

## The change that stops it happening again

1. **A refund ledger.** One record per refund, written before any call, with one live refund per brand and order.
2. **A stored idempotency key**, sent on every attempt, including after a crash.
3. **A timeout means unknown.** The worker asks the provider or retries with the same key, never a new one.
4. **Idempotent processing.** A stored decision is returned, never redone. Workers claim a refund with a lease and token, so a stale worker cannot overwrite the new owner.
5. **Model deadline and rules fallback.**
6. **Tests of both patterns** against a fake provider that answers late, plus local load and SIGKILL crash runs (`submission/08`, `12`): one refund per order.
7. **Reconciliation and an alert** at start-up and every 15 minutes. A duplicate becomes a critical dashboard alert (paging is not built yet).

**Lesson.** A timeout is not a failure, at-least-once delivery needs handlers that tolerate repeats, and a spend limit is not duplicate protection.
