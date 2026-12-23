"""Order export cleaning.

Reads the client's messy orders.csv and produces:
  1. a list of cleaned orders, each keyed by (tenant, order_id), and
  2. a report of what was fixed, rejected, or could not be decided.

Principles:
  * order_id is only unique inside a tenant, so the key is (tenant, order_id).
  * Normalise formats freely (phone, date, case, whitespace). That is a fix.
  * Never invent or repair money or state. If a value is wrong and the right
    value is a guess, the row is QUARANTINED: it stays visible for lookups
    but is locked against every state-changing action (cancel, address change,
    refund) until a human resolves it.
  * A row that cannot be tied to a tenant, an order id and a customer phone is
    REJECTED, because nothing safe can be done with it.
  * Standard library only.
"""
from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, asdict
from datetime import date
from pathlib import Path
from statistics import mode

TENANTS = ("aurora", "bytekart", "greenleaf")
STATUSES = ("placed", "packed", "shipped", "delivered", "cancelled")
EXPECTED_COLUMNS = ("order_id", "tenant", "phone", "item", "qty", "total_bdt",
                    "order_date", "status", "payment")
PAYMENTS = {"card": "card", "bkash": "bKash", "cod": "COD"}
MIN_ROWS_FOR_PRICE = 3  # rows needed before a unit price counts as the catalog price

# Reason codes. Report keys. Keep them stable: tests and the report use them.
FIXED_PHONE = "phone_normalised"
FIXED_DATE = "date_normalised"
FIXED_TEXT = "text_normalised"
DUPLICATE_REMOVED = "duplicate_removed"
REJ_TENANT = "unknown_tenant"
REJ_ORDER_ID = "bad_order_id"
REJ_PHONE = "bad_phone"
REJ_COLUMNS = "wrong_row_shape"
REJ_CONFLICT = "conflicting_duplicate_dropped"
Q_NEGATIVE_TOTAL = "negative_total"
Q_BAD_TOTAL = "unreadable_total"
Q_TOTAL_MISMATCH = "total_not_qty_x_unit_price"
Q_BAD_QTY = "bad_quantity"
Q_BAD_DATE = "impossible_or_unreadable_date"
Q_NO_STATUS = "status_missing"
Q_BAD_STATUS = "status_unknown_value"
Q_BAD_PAYMENT = "payment_unknown_value"
Q_CONFLICT = "conflicting_duplicate"


@dataclass
class Order:
    tenant: str
    order_id: str
    phone: str                      # +8801XXXXXXXXX
    item: str
    qty: int | None
    total_bdt: int | None
    order_date: date | None
    status: str | None
    payment: str | None
    source_rows: list[int] = field(default_factory=list)   # CSV line numbers (header is line 1)
    fixes: list[str] = field(default_factory=list)
    quarantine: list[str] = field(default_factory=list)    # reasons. Non-empty means locked.
    suggested: dict = field(default_factory=dict)          # NEVER applied, for a human to review

    @property
    def key(self) -> tuple[str, str]:
        return (self.tenant, self.order_id)

    @property
    def locked(self) -> bool:
        """True when no state-changing action (cancel, address, refund) is allowed."""
        return bool(self.quarantine)

    def to_json(self) -> dict:
        d = asdict(self)
        d["order_date"] = self.order_date.isoformat() if self.order_date else None
        d["locked"] = self.locked
        return d


@dataclass
class Rejected:
    line: int
    reason: str
    raw: dict


@dataclass
class CleanResult:
    orders: list[Order]
    rejected: list[Rejected]
    removed_duplicates: list[dict]
    catalog: dict[str, int]         # "tenant|item" -> unit price observed in the data
    rows_read: int

    def lookup(self, tenant: str, order_id: str) -> Order | None:
        for o in self.orders:
            if o.key == (tenant, order_id):
                return o
        return None

    def by_phone(self, tenant: str, phone: str) -> list[Order]:
        """Only ever this tenant's orders for this phone. This is the scoping rule."""
        return [o for o in self.orders if o.tenant == tenant and o.phone == phone]


# ── Field normalisers (pure, individually testable) ───────────────

def normalise_phone(raw: str) -> str | None:
    """Return +8801XXXXXXXXX, or None if this is not a Bangladeshi mobile number.

    Accepts +8801.., 8801.., 01.., with spaces or dashes. A valid mobile is
    '01' + operator digit 3..9 + 8 more digits.
    """
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("880"):
        digits = digits[3:]
    if len(digits) == 10 and digits.startswith("1"):
        digits = "0" + digits
    if re.fullmatch(r"01[3-9]\d{8}", digits):
        return "+880" + digits[1:]
    return None


_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def parse_date(raw: str) -> tuple[date | None, bool]:
    """Return (date, was_reformatted). (None, False) if unreadable or impossible.

    Formats: 2026-12-20, 07/12/2026 (day first, confirmed by the data: several
    values have a day above 12 and none has a month above 12), 4 Dec 2026.
    An impossible date such as 31/11/2026 returns None. It is never 'fixed'.
    """
    s = (raw or "").strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            return date.fromisoformat(s), False
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
        if m:
            d, mo, y = map(int, m.groups())
            return date(y, mo, d), True
        m = re.fullmatch(r"(\d{1,2})\s+([A-Za-z]{3})[A-Za-z]*\s+(\d{4})", s)
        if m and m.group(2).lower() in _MONTHS:
            return date(int(m.group(3)), _MONTHS[m.group(2).lower()], int(m.group(1))), True
    except ValueError:
        return None, False
    return None, False


def parse_int(raw: str) -> int | None:
    s = (raw or "").strip()
    return int(s) if re.fullmatch(r"-?\d+", s) else None


# ── Main entry point ──────────────────────────────────────────────

def clean_orders(path: str | Path) -> CleanResult:
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = [h.strip().lower() for h in next(reader)]
        if tuple(header) != EXPECTED_COLUMNS:
            raise ValueError(f"unexpected columns: {header}")
        raw_rows = [(i, row) for i, row in enumerate(reader, start=2)]

    rejected: list[Rejected] = []
    parsed: list[Order] = []

    for line, row in raw_rows:
        if len(row) != len(EXPECTED_COLUMNS):
            rejected.append(Rejected(line, REJ_COLUMNS, {"cells": row}))
            continue
        raw = dict(zip(EXPECTED_COLUMNS, row))
        order = _parse_row(line, raw, rejected)
        if order:
            parsed.append(order)

    orders, removed = _dedupe(parsed, rejected)
    catalog = _derive_catalog(orders)
    _check_totals(orders, catalog)
    return CleanResult(orders, rejected, removed, catalog, len(raw_rows))


def _parse_row(line: int, raw: dict, rejected: list[Rejected]) -> Order | None:
    tenant = raw["tenant"].strip().lower()
    if tenant not in TENANTS:
        rejected.append(Rejected(line, REJ_TENANT, raw))
        return None
    order_id = raw["order_id"].strip().upper()
    if not re.fullmatch(r"ORD-\d{4,}", order_id):
        rejected.append(Rejected(line, REJ_ORDER_ID, raw))
        return None
    phone = normalise_phone(raw["phone"])
    if phone is None:
        rejected.append(Rejected(line, REJ_PHONE, raw))
        return None

    o = Order(tenant=tenant, order_id=order_id, phone=phone,
              item=re.sub(r"\s+", " ", raw["item"]).strip(),
              qty=None, total_bdt=None, order_date=None, status=None,
              payment=None, source_rows=[line])

    if raw["phone"].strip() != phone:
        o.fixes.append(FIXED_PHONE)
    if raw["item"] != o.item or raw["tenant"] != tenant or raw["order_id"] != order_id:
        o.fixes.append(FIXED_TEXT)

    qty = parse_int(raw["qty"])
    if qty is None or qty <= 0:
        o.quarantine.append(Q_BAD_QTY)
    else:
        o.qty = qty

    total = parse_int(raw["total_bdt"])
    if total is None:
        o.quarantine.append(Q_BAD_TOTAL)
    elif total <= 0:
        o.quarantine.append(Q_NEGATIVE_TOTAL)
        o.suggested["total_bdt"] = abs(total)   # a guess. Never applied.
    else:
        o.total_bdt = total

    d, reformatted = parse_date(raw["order_date"])
    if d is None:
        o.quarantine.append(Q_BAD_DATE)
    else:
        o.order_date = d
        if reformatted:
            o.fixes.append(FIXED_DATE)

    st = raw["status"].strip().lower()
    if not st:
        o.quarantine.append(Q_NO_STATUS)
    elif st not in STATUSES:
        o.quarantine.append(Q_BAD_STATUS)
    else:
        o.status = st

    pay = PAYMENTS.get(raw["payment"].strip().lower())
    if pay is None:
        o.quarantine.append(Q_BAD_PAYMENT)
    else:
        o.payment = pay
    return o


def _content(o: Order) -> tuple:
    return (o.phone, o.item, o.qty, o.total_bdt, o.order_date, o.status, o.payment)


def _dedupe(parsed: list[Order], rejected: list[Rejected]) -> tuple[list[Order], list[dict]]:
    groups: dict[tuple[str, str], list[Order]] = defaultdict(list)
    for o in parsed:
        groups[o.key].append(o)
    out: list[Order] = []
    removed: list[dict] = []
    for key, group in groups.items():
        first = group[0]
        for dup in group[1:]:
            if _content(dup) == _content(first):
                first.source_rows += dup.source_rows
                removed.append({"tenant": key[0], "order_id": key[1],
                                "lines": dup.source_rows, "kept_line": first.source_rows[0]})
            else:
                # Same key, different content: we cannot know which is right.
                # Keep the first and lock it. Report the other as rejected.
                if Q_CONFLICT not in first.quarantine:
                    first.quarantine.append(Q_CONFLICT)
                first.source_rows += dup.source_rows
                rejected.append(Rejected(dup.source_rows[0], REJ_CONFLICT,
                                         {"tenant": key[0], "order_id": key[1]}))
        out.append(first)
    return out, removed


def _derive_catalog(orders: list[Order]) -> dict[str, int]:
    """Unit price per (tenant, item), taken as the most common qty-weighted price.

    Derived from the data, not hard-coded, so a new item or price just works.
    Only rows with a clean qty and a positive total vote.
    """
    prices: dict[str, list[int]] = defaultdict(list)
    for o in orders:
        if o.qty and o.total_bdt and o.total_bdt % o.qty == 0:
            prices[f"{o.tenant}|{o.item}"].append(o.total_bdt // o.qty)
    return {k: mode(v) for k, v in prices.items() if len(v) >= MIN_ROWS_FOR_PRICE}


def _check_totals(orders: list[Order], catalog: dict[str, int]) -> None:
    for o in orders:
        price = catalog.get(f"{o.tenant}|{o.item}")
        if price and o.qty and o.total_bdt and o.total_bdt != price * o.qty:
            o.quarantine.append(Q_TOTAL_MISMATCH)
            o.suggested["total_bdt"] = price * o.qty


# ── Report ────────────────────────────────────────────────────────

def build_report(result: CleanResult) -> dict:
    fixes = Counter(f for o in result.orders for f in o.fixes)
    quarantined = [o for o in result.orders if o.locked]
    q_reasons = Counter(r for o in quarantined for r in o.quarantine)
    q_examples: dict[str, list[str]] = defaultdict(list)
    for o in quarantined:
        for r in o.quarantine:
            if len(q_examples[r]) < 5:
                q_examples[r].append(f"{o.tenant}/{o.order_id}")
    collisions = defaultdict(set)
    for o in result.orders:
        collisions[o.order_id].add(o.tenant)
    multi = sorted(k for k, v in collisions.items() if len(v) > 1)
    return {
        "rows_read": result.rows_read,
        "orders_kept": len(result.orders),
        "usable_for_actions": sum(1 for o in result.orders if not o.locked),
        "fixed": {
            "rows_with_a_fix": sum(1 for o in result.orders if o.fixes),
            "by_rule": dict(fixes),
        },
        "rejected": {
            "count": len(result.rejected),
            "by_reason": dict(Counter(r.reason for r in result.rejected)),
            "rows": [{"line": r.line, "reason": r.reason} for r in result.rejected],
        },
        "duplicates_removed": {
            "count": len(result.removed_duplicates),
            "rows": result.removed_duplicates,
        },
        "could_not_decide": {
            "quarantined_orders": len(quarantined),
            "by_reason": dict(q_reasons),
            "examples": dict(q_examples),
            "rule": "Quarantined orders stay readable but are locked against cancel, "
                    "address change and refund until a human resolves them.",
        },
        "order_id_collisions": {
            "ids_used_by_more_than_one_tenant": len(multi),
            "note": "order_id is unique only within a tenant. The key is (tenant, order_id).",
        },
        "catalog_unit_prices": result.catalog,
    }


def report_markdown(report: dict) -> str:
    L = ["# Order cleaning report", ""]
    L += [f"- Rows read: {report['rows_read']}",
          f"- Orders kept: {report['orders_kept']} "
          f"({report['usable_for_actions']} usable for actions, "
          f"{report['could_not_decide']['quarantined_orders']} locked)",
          f"- Duplicates removed: {report['duplicates_removed']['count']}",
          f"- Rejected rows: {report['rejected']['count']}",
          f"- Order ids shared by more than one brand: "
          f"{report['order_id_collisions']['ids_used_by_more_than_one_tenant']}", ""]
    L += ["## Fixed", ""] + [f"- {k}: {v}" for k, v in sorted(report["fixed"]["by_rule"].items())]
    L += ["", "## Could not decide (locked)", ""]
    for k, v in sorted(report["could_not_decide"]["by_reason"].items()):
        ex = ", ".join(report["could_not_decide"]["examples"].get(k, []))
        L.append(f"- {k}: {v} (e.g. {ex})")
    L += ["", report["could_not_decide"]["rule"], ""]
    return "\n".join(L)
