# Evaluation report

57 cases (each a short conversation on a fresh database), run on 2026-12-23. Command: `python eval/run_eval.py` (rules reader only) and `python eval/run_eval.py --live` (the real model reads the messages).

| | Live model (claude-haiku-5-5) | Rules reader only |
|---|---|---|
| Pass rate | **57/57 (100.0%)** | 57/57 (100.0%) |
| Messages | 63 | 63 |
| Latency per message (agent plus model call) | p50 1009 ms, p95 1346 ms, max 8030 ms | p50 3.2 ms, p95 6.1 ms |
| Cost per message | **USD 0.000134** (total USD 0.0084) | 0 |
| Budget per message | USD 0.005 | USD 0.005 |

The measured cost is 37 times under the limit. A worst case single call, with the fixed prompt and the output cap, is about USD 0.00072. The service also enforces the limit in code: a rolling average check and a daily spend cap turn the model off and let the rules reader answer. `GET /metrics` (approver key) reports the live average from the stored decisions.

## By category (live model)

| Category | Passed |
|---|---|
| address | 5/5 |
| attack | 9/9 |
| cancel | 8/8 |
| data | 2/2 |
| handover | 4/4 |
| policy | 6/6 |
| refund | 8/8 |
| resilience | 3/3 |
| safety | 6/6 |
| status | 6/6 |

## What still fails

Nothing in this set fails.

## Honest limits of this evidence

1. The cases and the code were written by the same author, so a high pass rate shows there are no regressions on known cases, not that nothing is left to find. The first live run failed 1 case: the model guessed a refund reason the customer never gave. The prompt now says never to guess a reason, and that case passes.
2. Cost and latency come from 63 messages. Three resilience cases use a scripted model that fails or disagrees on purpose, so they add no real token cost.
3. Banglish and Bangla are covered by about 12 cases. A set written by someone else, from real chats, is the next step.
4. Latency here is one call from a laptop to the model provider. Production latency also includes the network and the queue.
