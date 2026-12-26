# Crash test report (production requirement: "kill your service in the middle of a refund")

Script: `loadtest/crash_test.py`. Command: `FDE_MOCK_PAYMENTS=path/to/mock_payments.py python loadtest/crash_test.py [--refunds 8] [--kills 2]`. Run on 2026-12-27 against HR's real payment mock (10% 429, 15% 500, 20% answer after 12 s).

## What it does

1. Starts the mock and the real service (a separate `uvicorn` process) on a fresh database.
2. Creates N refunds above BDT 2,000 (a damage claim, then a photo) and approves them all through the approver API.
3. Watches the ledger. As soon as a refund is in `sending`, it sends `SIGKILL` to the service: no warning, no clean shutdown. Then it restarts the service on the same database. It repeats this for each kill.
4. Waits for every refund to reach a final state.
5. Audits the provider: one refund per order, the right amount, nothing paid that was not approved. It also reads each refund's audit trail for `resumed_after_crash`.

## Results

| Run | Refunds | Kills (all landed while a refund was `sending`) | Final states | Time to finish | Money at provider | Resumed after a crash | Checks |
|---|---|---|---|---|---|---|---|
| 1 | 8 | 2 | 8 succeeded | 25 s | BDT 37,500 | 2 | 8 of 8 |
| 2 | 10 | 3 | 10 succeeded | 4 s | BDT 47,500 | 2 | 8 of 8 |
| 3 | 12 | 2 | 12 succeeded | 7 s | BDT 60,000 | 2 | 8 of 8 |

In every run the provider held exactly one refund per order and the money at the provider equalled the sum of the succeeded refunds. The mock is random, so these are three samples, not a proof.

## How the service survives it

1. The refund record and its idempotency key are written before any call to the provider, so after a restart the same key is sent again. A retry of a refund that already went through returns the stored refund and moves no money.
2. A refund left in `sending` has a lease. When the lease runs out, the worker claims it again, marks the attempt as resumed after a crash, and asks the provider first if the outcome may be unknown.
3. A worker that was killed cannot overwrite the new owner, because every update carries the claim token.

## Limits

1. The lease is 60 s by default. The test sets `FDE_LEASE_SECONDS=8` so it runs quickly. In production a refund that was mid-send when the process died is picked up 60 to about 62 s after the restart, not at once.
2. The test kills only the service. The provider and the database disk stay up. It does not test losing the disk or the host, or a power cut in the middle of a database write (SQLite with `synchronous=FULL` and WAL is used for that, but this test does not prove it).
3. The worker sends refunds one at a time, so a kill usually catches one or two refunds in `sending`, not all of them.
4. The messaging side (held messages and events left mid-processing) is covered by unit tests, not by this script.
