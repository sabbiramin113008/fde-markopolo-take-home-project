# Team plan: two juniors, two weeks

**Goal for the two weeks:** take the prototype from one box and a mock provider to something one brand can use for real, without any chance of paying twice or showing one customer another's data.

## Who does what

| | Junior A (backend) | Junior B (data and quality) | Me |
|---|---|---|---|
| Week 1 | Move SQLite tables to Postgres behind the existing interfaces. Add tenant id and row level security. | Grow the evaluation set from 57 to 150 cases using real, anonymised chats. Add a Banglish and Bangla section. | Review every change. Own the refund ledger, the provider client and the approver API. Run the live model for the first time. |
| Week 2 | Queue with per-customer ordering. Reconciliation job against the provider. | Nightly evaluation run on the live model. Dashboard for cost, latency and pending approvals. | Pilot with one brand. Fix what the live model shows. Write the runbook. |

## What I will not build in two weeks

1. Anything new on top of the photo check. A basic vision check of damage photos exists as an advisory step, and a person still approves every photo-based refund. The juniors do not extend it.
2. Voice messages.
3. Self-serve policy editing. Policy files are edited by us, with a review.
4. More than one brand. We pilot with one.
5. Any change to how money moves. The ledger and provider client stay mine, and the juniors do not touch them.

## How I will check their work

1. Small pull requests, one a day at most. I read each before it merges.
2. The CI gate: tests plus the evaluation must pass, and any safety or attack case failing blocks the release.
3. A rule for both: no change merges without a test that fails without it.
4. Two hours a week of pairing on the hardest piece, instead of reviewing only afterwards.
5. A cross-brand test in CI: customer A of brand 1 must get nothing about customer B or brand 2. Junior A owns it and I check it first.
6. Friday demo of the running system, not slides.
7. I will say early what "done" means for each item, in writing, so no one guesses.

## Risks

Postgres with row level security is the riskiest week-one task. If it slips, we keep SQLite for the pilot, which already runs as one process, and move later.
