# Team plan: two juniors, two weeks

Goal: take the prototype from one server and a mock provider to something one brand can use for real, with no chance of paying twice or showing one customer another's data.

## Who does what

| | Junior A (backend) | Junior B (data and quality) | Me |
|---|---|---|---|
| Week 1 | Move the SQLite tables to Postgres behind the existing interfaces. Add tenant id and row level security. | Grow the evaluation set from 65 to 150 cases using real, anonymised chats, with more Bangla and Banglish. | Review every change. Own the refund ledger, the provider client and the approver API. |
| Week 2 | Queue with per-customer ordering. Paging when reconciliation finds a mismatch. | Nightly evaluation run on the live model, with an alert when the pass rate drops. | Pilot with one brand. Fix what real traffic shows. Write the runbook. |

## What I will not build in two weeks

1. Anything more on the photo check. It stays advisory, and a person approves every photo refund.
2. Voice messages.
3. Self-serve policy editing. We edit the policy files, with a review.
4. More than one brand. We pilot with one.
5. Any change to how money moves. The ledger, the provider client and the approver API stay with me.

## How I will check their work

1. Small pull requests, at most one a day each, and I read every one before it merges.
2. CI runs the tests and the evaluation, and any failing safety or attack case blocks the merge.
3. No change merges without a test that fails without it.
4. Two hours a week of pairing on the hardest piece.
5. A cross-brand test in CI: a customer of one brand gets nothing about another customer or brand. Junior A writes it and I check it first.
6. A demo of the running system every Friday.
7. Before each task starts, I write down what "done" means for it.

## Risk

Postgres with row level security is the riskiest week-one task. If it slips, the pilot runs on SQLite, which already works as one process, and the move happens after.
