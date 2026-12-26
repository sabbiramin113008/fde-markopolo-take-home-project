# Code review: `pr/refund.py` ("Add refund endpoint. Tested locally, please approve.")

**Verdict: request changes. Do not merge.** This file can pay a customer twice, pay nobody and say it paid, refund another brand's order, and log a payment key. The idea of an automatic limit of BDT 2,000 is right and worth keeping. I would like to pair on the rewrite.

Problems are in order of severity. Each has the comment I would post.

## Blockers

1. **Retries without an idempotency key (lines 12 to 20).**
   > Each retry is a new refund if the first request reached the provider. A timeout does not mean the money did not move. This is the same bug as the 18 Dec incident (12 orders paid twice, BDT 16,510). Create the refund record first with a stable id, send it as `Idempotency-Key` on every attempt, and after a timeout ask the provider's `GET /refunds` before sending again. Note that even without retries, calling `refund()` twice for the same order pays twice, because the function never checks whether the order is already `refunded`. Add a database rule that allows one live refund per order.

2. **The order is marked `refunded` even when every attempt failed (lines 21 to 24).**
   > The loop has no success check. After three failures the code still updates the order and returns `ok`. The customer is told the refund happened and no money moved. Mark success only after the provider confirms, and keep a state for "unknown, being checked".

3. **No tenant in the query (line 8).**
   > Order ids repeat across brands (ORD-2001 exists in Aurora and ByteKart). `tenant` is passed in and never used, so this can refund the wrong brand's order. Look up by `(tenant, order_id)` and confirm the order belongs to the requesting customer.

4. **SQL injection (lines 8 and 21).**
   > `order_id` is formatted into the SQL string twice. Use parameters: `execute("... WHERE tenant=? AND order_id=?", (tenant, order_id))`.

5. **Approval bypass (lines 7 and 10 to 11).**
   > `approved` is a plain argument. Any caller can pass `True` and skip approval, and nothing records who approved. Approval must be a stored record made by an authenticated approver, checked on the server, with the approver's name and time kept.

6. **Live key in source and in the log (lines 3 and 23).**
   > A payment key is committed and `print` writes it to the logs with every refund. Treat it as leaked: rotate it. Read keys from the environment or a secret store and never log them.

## Serious

7. **The amount comes from the caller (line 9).**
   > Refund what the order says, not what the request says. As written it can be larger than the order total, zero, or negative, and `float(amount)` accepts garbage. The row that was fetched (`total_bdt`, `status`) is never used. Use whole taka as integers, cap at the order total less earlier refunds, and refuse cancelled, undelivered or already refunded orders.

8. **Missing order crashes the function (line 8).**
   > `fetchone()` returns `None` for an unknown order. Check it and return a clear error.

9. **No timeout, and every error is swallowed (lines 14 to 20).**
   > `requests.post` has no timeout, so a worker can hang for a long time, which is how a queue hands the same message to a second worker. `except Exception: pass` hides the reason. Set a timeout, catch specific errors, and record the last error on the refund.

10. **Not atomic (lines 12 to 22).**
    > The payment and the database update are separate, so a crash between them leaves no truth to recover from. Write the intent first (`sending`), then the result, and make start-up finish or report every unfinished refund.

11. **Wrong contract for our provider.**
    > The mock expects `tenant`, `order_id` and `amount_bdt` at `/refund`. This sends `order` and `amount` to `payments.example.com` with an `Authorization` header. It would not work as written, which suggests it was not run against the provider.

## Smaller

12. **`approved == False`** (line 10) is false when `approved` is `None`, because `None == False` is false. A caller that passes `None` skips the approval check. Remove the argument (see 5).
13. **One shared SQLite connection with `check_same_thread=False`** is not safe for concurrent requests. Use a connection per request or a pool.
14. **No tests, no audit trail.** "Tested locally" is not enough for money. Add tests for: slow provider, duplicate request, two approvers at once, and a crash mid-refund.
15. **Module-level state** (database opened on import) makes the file hard to test.

## What to keep

The idea of a limit under which refunds are automatic, and a named path above it that needs a human. The rewrite keeps it as a rule in code: above BDT 2,000 needs an approver, and exactly 2,000 is automatic.
