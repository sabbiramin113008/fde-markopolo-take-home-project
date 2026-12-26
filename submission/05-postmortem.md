# Postmortem: customers refunded twice, 18 December

**Summary.** Between 02:00 and 02:27 (+06:00) the old worker processed 60 refunds. **12 orders were paid twice, BDT 16,510 extra.** Finance found it, not monitoring. No customer data was exposed. Source: `incident/report.txt` and `worker.log`. The orders are not in the current export, so check the provider's records before reclaiming money.

## Which orders, how much

| Cause | Orders (extra paid, BDT) | Total |
|---|---|---|
| A. Client timeout, then retry | ORD-3004 (820), 3013 (1,600), 3022 (1,450), 3031 (1,900), 3040 (820), 3049 (820), 3058 (1,450) | 8,860 |
| B. Queue redelivery, slow first worker also pays | ORD-3007 (1,900), 3020 (1,600), 3033 (1,900), 3046 (1,600), 3059 (650) | 7,650 |
| **Total** | **12 orders** | **16,510** |

First duplicate 02:02:41 (ORD-3004). Message m507 went to worker 1 at 02:04:08 (model call 41 s), to worker 2 at 02:04:41 (paid in 2 s), and then worker 1 paid again. Last duplicate 02:27:38.

## Root causes

1. **No idempotency key**, though the provider supports one, so a retry was a new refund.
2. **A timeout was treated as a failure.** The client waits 5 s, the provider finishes slow requests after about 8 s, and nothing asked it afterwards.
3. **Visibility timeout (30 s) shorter than the slowest job (41 s)**, so the queue gave the message to a second worker.
4. **Consumer not idempotent**, no deadline on the model call, and **no refund record or uniqueness rule**, so two refunds for one order were accepted.
5. **No reconciliation** against the provider's list and **no alert** on a second refund.
6. **The BDT 2,000 limit was the only control.** Every amount was under it, so no human saw any.

## Immediate fix

1. Route all refunds to a person until the permanent fix is live.
2. Confirm the 12 double payments with the provider, recover BDT 16,510, and tell finance.
3. Send an idempotency key on every call, check for an earlier refund, raise the visibility timeout above 41 s, add a model deadline.

## The change that stops it happening again

1. **A refund ledger** written before any call, with one live refund per brand and order, and a **stored idempotency key** sent on every attempt, including after a crash.
2. **A timeout means unknown.** The worker asks the provider or retries with the same key, never a new one.
3. **Idempotent processing.** A stored decision is returned, never redone, and a lease and token stop a stale worker overwriting the new owner. The model call has a deadline and rules fallback.
4. **Reconciliation** at start-up and every 15 minutes, with a dashboard alert on a duplicate (paging is not built yet).
5. **Tests of both patterns** against a late-answering fake provider, plus load and crash runs.
