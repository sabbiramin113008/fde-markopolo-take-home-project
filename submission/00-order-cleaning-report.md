# Order cleaning report

Part A, item 1. Input: the client's `orders.csv`. Code: `src/fde/cleaning.py`, tests: `tests/test_cleaning.py`. Run it with `PYTHONPATH=src python3 -m fde.clean path/to/orders.csv --out build`. The cleaned file is written to `build/` and is not committed.

## Result

| | Count |
|---|---|
| Rows read | 185 |
| Orders kept | 184 |
| Usable for actions (cancel, address change, refund) | 156 |
| Locked until a person resolves them | 28 |
| Exact duplicates removed | 1 |
| Rows rejected | 0 |

## Fixed

1. Dates, 107 rows. The file mixes `2026-12-20`, `07/12/2026` and `4 Dec 2026`. All are stored as one format. Slash dates are read day first, because 27 of them have a first number above 12 and none has a second number above 12.
2. Phone numbers, 134 rows. The file mixes `+8801...`, `8801...`, `01...` and `01711-000001`. All are stored as `+8801XXXXXXXXX`, because the phone number decides whose order it is.

## Could not decide, so locked (28 orders)

A locked order can still be looked up. It cannot be cancelled, changed or refunded until a person resolves it.

1. Status missing, 26 orders. Guessing could allow a cancel on an order that has already shipped.
2. Impossible date, 1 order: ByteKart ORD-1010 is dated `31/11/2026`.
3. Negative total, 1 order: Aurora ORD-1005 has a total of -13,600 BDT.

## Removed

1. One exact duplicate row, Aurora ORD-1010. The first copy is kept.

## Order ids repeat across brands

61 order ids, for example ORD-2001, exist in two or three brands. Every lookup uses brand and order id together, and an order is shown only to the customer whose phone number matches in that brand.

## Price check

The file has no price list. The cleaner takes each item's most common unit price in the data (at least 3 orders) and locks any order whose total does not equal quantity times that price. No order in this file failed that check.

## Limits

1. Reading slash dates day first is an inference from this file. If the client uses another convention, the 62 slash dates need a second look.
