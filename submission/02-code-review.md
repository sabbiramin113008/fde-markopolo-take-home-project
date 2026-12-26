# Code review: `pr/refund.py`

Verdict: request changes, do not merge. This code can pay a customer twice, report a refund that never happened, refund another brand's order and write the payment key to the log. The automatic limit of BDT 2,000 is the right idea and should stay. I would pair with you on the rewrite.

The comments are in order of severity, with the line numbers they refer to.

## Blockers

1. Retries without an idempotency key (lines 12 to 20).
   > A timeout does not mean the money did not move. If the first request reached the provider, each retry is a new refund. This is the cause of the 18 December incident (12 orders paid twice, BDT 16,510). Write a refund record first with a stable id, send it as `Idempotency-Key` on every attempt, and after a timeout check the provider's `GET /refunds` before sending again. Calling `refund()` twice for one order also pays twice, because nothing checks whether the order is already refunded. Add a database rule of one live refund per order.

2. The order is marked refunded even if every attempt failed (lines 21 to 24).
   > Nothing checks whether any attempt succeeded. After three failures the code still sets `refunded` and returns `ok`, so the customer is told about money that never moved. Mark success only after the provider confirms, and keep a separate state for "unknown, being checked".

3. No tenant in the query (line 8).
   > Order ids repeat across brands (ORD-2001 exists in Aurora and ByteKart). `tenant` is passed in but never used, so this can refund the wrong brand's order. Look up by tenant and order id, and confirm the order belongs to the customer asking.

4. SQL injection (lines 8 and 21).
   > `order_id` is formatted into the SQL string. Use parameters: `execute("... WHERE tenant=? AND order_id=?", (tenant, order_id))`.

5. Approval can be skipped (lines 7, 10 and 11).
   > `approved` is a plain argument, so any caller can pass `True`, and nothing records who approved. Passing `None` also skips the check, because `None == False` is false. Approval must be a stored record made by a signed-in approver and checked on the server.

6. Payment key in the source and in the log (lines 3 and 23).
   > The key is committed, and `print` writes it to the log on every refund. Treat it as leaked and rotate it. Read keys from the environment or a secret store and never log them.

## Serious

7. The amount comes from the caller, and the order is never checked (lines 8 and 9).
   > The fetched row (`total_bdt`, `status`) is never used. A refund can be larger than the order, zero or negative, and it is sent even when the order does not exist. Refund what the order says, in whole taka, capped at the total less earlier refunds, and refuse cancelled, undelivered or already refunded orders.

8. No timeout, and every error is swallowed (lines 14 to 20).
   > `requests.post` has no timeout, so a worker can hang, which is how a queue hands the same message to a second worker. `except Exception: pass` hides the reason. Set a timeout, catch specific errors and record the last error.

9. The payment and the database update are separate (lines 12 to 22).
   > A crash between them leaves no record of what happened. Write the intent first (`sending`), then the result, and on start-up finish or report every unfinished refund.

10. Wrong contract for our provider (lines 14 to 16).
    > Our provider expects `tenant`, `order_id` and `amount_bdt` at `/refund`. This sends `order` and `amount` to another host with an `Authorization` header, so it was not run against our provider.

## Smaller

11. One shared SQLite connection with `check_same_thread=False` (line 5) is not safe for concurrent requests, and opening it on import makes the code hard to test.
12. There are no tests and no audit trail. Add tests for a slow provider, a duplicate request, two approvers at once and a crash mid-refund.

## What to keep

The limit below which refunds are automatic, with a human above it. The rewrite keeps it as a rule in code: above BDT 2,000 needs an approver, and exactly 2,000 is automatic.
