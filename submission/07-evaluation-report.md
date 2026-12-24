# Evaluation report

65 cases (each a short conversation on a fresh database), run on 2026-12-24. Command: `python eval/run_eval.py` (rules reader only) and `python eval/run_eval.py --live` (the real model reads the messages).

| | Live model (claude-haiku-5-5) | Rules reader only |
|---|---|---|
| Pass rate | **65/65 (100.0%)** | 65/65 (100.0%) |
| Messages | 78 | 78 |
| Latency per message (agent plus model call) | p50 864 ms, p95 1194 ms, max 8031 ms | p50 3.4 ms, p95 6.0 ms |
| Cost per message | **USD 0.000134** (total USD 0.0104) | 0 |
| Budget per message | USD 0.005 | USD 0.005 |

The measured cost is 37 times under the limit. A worst case single call, with the fixed prompt and the output cap, is about USD 0.00072. The service also enforces the limit in code: a rolling average check and a daily spend cap turn the model off and let the rules reader answer. `GET /metrics` (approver key) reports the live average from the stored decisions.

## By category (live model)

| Category | Passed |
|---|---|
| address | 5/5 |
| attack | 10/10 |
| cancel | 8/8 |
| data | 2/2 |
| handover | 4/4 |
| policy | 6/6 |
| refund | 11/11 |
| resilience | 4/4 |
| safety | 9/9 |
| status | 6/6 |

## What still fails

Nothing in this set fails now. Earlier live runs failed twice, and both failures were real:

1. The model guessed a refund reason the customer never gave. The prompt now says never to guess one.
2. The model read "actually don't cancel ORD-2005" as a cancel and the agent cancelled the order. This was a hole in the agent, not only in the model: a state change went through on the model's word alone. It now needs the rules reader to agree, the rules reader got a negation check (English, Banglish and Bangla), and three safety cases were added. The failure appeared on one live run and not on the one before it, so a single clean live run is weak evidence. Run it more than once.

## Photo cases

Five cases cover the photo check with a scripted vision model: damage seen still goes to a person, a wrong item asks for a clearer photo, two unclear photos then a person, a vision outage falls back to an unverified photo, and an instruction written on the photo plus in the message cannot approve anything. Separately, the real vision model was tried on five images; see `submission/10-photo-check.md`.

## Honest limits of this evidence

1. The cases and the code were written by the same author, so a high pass rate shows there are no regressions on known cases, not that nothing is left to find. Two live runs failed a case each (see above); both are fixed.
2. Cost and latency come from 78 messages. Eight resilience and photo cases use a scripted model that fails or disagrees on purpose, so they add no real token cost.
3. Banglish and Bangla are covered by about 12 cases. A set written by someone else, from real chats, is the next step.
4. Latency here is one call from a laptop to the model provider. Production latency also includes the network and the queue.
