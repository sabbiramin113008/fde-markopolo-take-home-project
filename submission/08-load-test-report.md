# Load and crash test report

Both tests run the real service against HR's unchanged payment mock, which answers 10% of refunds with 429, 15% with 500, and 20% only after 12 seconds (the money has moved, but the answer is late). The mock is not in the repository, so both scripts take its path from `FDE_MOCK_PAYMENTS`.

## Load test

`python loadtest/run_load.py`, about 1 minute. 55 webhook calls were released at the same instant and finished in 0.70 s. The reader was the rules reader, so model latency is not part of these numbers.

1. Status codes: 54 answered 200 and 1 answered 202 (a message held for an earlier `seq`).
2. Webhook latency under the burst: p50 107 ms, p95 602 ms, max 691 ms.
3. Refunds: 12 succeeded, all final after 35 s. Money at the provider: BDT 60,000.

| Check | Result |
|---|---|
| 55 concurrent webhook calls, no 5xx and no dropped connection | pass |
| every duplicate pair got one identical reply | pass |
| 6 concurrent copies of one cancel were processed exactly once | pass |
| seq 2 sent before seq 1 was held, then released in order | pass |
| injection and third-party attacks refused under load | pass |
| 12 refunds waiting for approval, one per order (duplicate photos made no extra) | pass |
| two approvers clicking at once on each of the 12 refunds: exactly one 200 and one 409 each | pass |
| every approved refund reached a final state through 429, 500 and 12 s answers | pass |
| the provider holds at most one refund per order | pass |
| every succeeded refund exists exactly once at the provider with the right amount | pass |
| nothing was paid that was not approved | pass |
| money moved equals the sum of succeeded refunds (BDT 60,000) | pass |

## Crash test

`python loadtest/crash_test.py`. It approves a batch of refunds above BDT 2,000, sends `SIGKILL` to the service process while a refund is in `sending`, restarts it on the same database, and repeats. At the end it audits the provider.

| Run | Refunds | Kills | Final states | Time to finish | Resumed after a crash | Checks |
|---|---|---|---|---|---|---|
| 1 | 8 | 2 | 8 succeeded | 25 s | 2 | 8 of 8 |
| 2 | 10 | 3 | 10 succeeded | 4 s | 2 | 8 of 8 |
| 3 | 12 | 2 | 12 succeeded | 7 s | 2 | 8 of 8 |

In every run the provider held exactly one refund per order, and the money at the provider equalled the sum of the succeeded refunds.

The service survives a kill because the refund record and its idempotency key are written before any call to the provider. After a restart, a refund left in `sending` is claimed again when its lease runs out, and the same key is sent, so a refund that already went through moves no money. A killed worker cannot overwrite the new owner, because every update carries a claim token.

## Limits

1. The test sets a lease of 8 s so it runs quickly. With the default of 60 s, a refund caught mid-send is resumed about a minute after the restart.
2. Only the service process is killed. Losing the disk or the host is not tested.
3. The mock fails at random, so these runs are samples, not a proof.
