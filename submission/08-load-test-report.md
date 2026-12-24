# Load test report

Run with `python loadtest/run_load.py` (about 1 minute). The service ran on the rules reader for this test, so model latency is not in these numbers. The run below is the one saved by the script.

Real service and HR's real payment mock (10% 429, 15% 500, 20% answer after 12 s). 55 webhook calls in 0.70 s, all released at the same instant.

1. Status codes: {200: 54, 202: 1}.
2. Webhook latency under the burst: p50 106.7 ms, p95 602.4 ms, max 690.6 ms.
3. Refunds: {'succeeded': 12}, final after 35 s. Money at the provider: BDT 60000.
4. Checks passed: 12/12.

| Check | Result |
|---|---|
| 55 concurrent webhook calls, no 5xx and no dropped connection | pass ({200: 54, 202: 1}) |
| every duplicate pair got one identical reply | pass |
| 6 concurrent copies of one cancel: processed exactly once | pass (fresh=1) |
| seq 2 sent before seq 1 was held, then released in order | pass (done) |
| injection and third-party attacks refused under load | pass |
| 12 refunds waiting for approval, one per order (duplicate photos made no extra) | pass (pending=12) |
| two approvers clicking at once on 12 refunds: exactly one 200 and one 409 each | pass ({'d5a4a4': [200, 409], 'b05f92': [200, 409], '837f8f': [200, 409]}) |
| every approved refund reached a final state (worker rode out 429, 500 and 12 s slow answers) | pass ({'succeeded': 12} after 35s) |
| provider holds at most one refund per order (no double payment) | pass ({}) |
| every succeeded refund exists exactly once at the provider with the right amount | pass (12 succeeded) |
| nothing was paid that was not approved | pass |
| money moved equals the sum of succeeded refunds | pass (60000 vs 60000) |
