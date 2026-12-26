# Order cleaning report (Part A, item 1)

Input: the client's `orders.csv`, 185 rows. Command: `PYTHONPATH=src python3 -m fde.clean path/to/orders.csv --out build`. Code: `src/fde/cleaning.py`, tests: `tests/test_cleaning.py`. The full output is `build/cleaning_report.md` and `build/cleaned_orders.json` (not committed, so no customer data is in the repository).

## Result

| | Count |
|---|---|
| Rows read | 185 |
| Orders kept | 184 |
| Usable for actions (cancel, address change, refund) | 156 |
| Locked until a person resolves them | 28 |
| Exact duplicates removed | 1 |
| Rows rejected outright | 0 |
| Order ids that appear in more than one brand | 61 |

## What I fixed

1. **Dates, 107 rows.** The file mixes `2026-12-20`, `07/12/2026` and `4 Dec 2026`. All are stored as one date. I read slash dates day first. The data supports this: 27 slash dates have a first number above 12 and none has a second number above 12.
2. **Phone numbers, 134 rows.** The file mixes `+8801...`, `8801...`, `01...` and `01711-000001`. All are stored as `+8801XXXXXXXXX`. The phone number is how the service decides whose order it is, so every format must match the number the customer messages from.

## What I could not decide, so I locked it (28 orders)

A locked order can still be read, so a customer can ask where it is. It cannot be cancelled, changed or refunded until a person resolves it.

1. **Status missing, 26 orders.** I do not guess whether an order has shipped. A wrong guess would allow a cancel on a shipped order.
2. **Impossible date, 1 order.** `31/11/2026` (ByteKart ORD-1010) does not exist. I did not "fix" it into another date.
3. **Negative total, 1 order.** Aurora ORD-1005 has a total of -13,600 BDT. A refund on it could send money the wrong way.

## What I removed

1. **One exact duplicate row**, Aurora ORD-1010 (identical in every column, including the blank status). The first copy is kept.

## A trap I handled

Order ids repeat across brands: 61 ids (for example ORD-1010 or ORD-2001) exist in two or three brands. Every lookup uses the pair (brand, order id), and an order is only shown to a customer whose phone number matches in that brand. Looking up by order id alone would show one brand's order to another brand's customer, which is the failure the client described.

## Limits

1. The day-first reading is an inference from this file, not from the client. If they confirm a different convention, the 62 slash dates need a second look.
2. I checked totals only for sign. I did not compare each item's price with its usual price, because the file has no price list.
