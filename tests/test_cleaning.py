import csv
import tempfile
import unittest
from datetime import date
from pathlib import Path

from fde import cleaning as c

HEADER = list(c.EXPECTED_COLUMNS)


def run(rows):
    """Write rows (lists of 9 cells) to a temp CSV and clean it."""
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "orders.csv"
        with open(p, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(HEADER)
            w.writerows(rows)
        return c.clean_orders(p)


def row(order_id="ORD-1000", tenant="aurora", phone="01716252221", item="Cotton kurti",
        qty="2", total="2900", dt="2026-12-02", status="placed", pay="card"):
    return [order_id, tenant, phone, item, qty, total, dt, status, pay]


class PhoneTests(unittest.TestCase):
    def test_all_four_formats_normalise_to_one(self):
        for raw in ("+8801716252221", "01716252221", "01716-252221", "8801716252221"):
            self.assertEqual(c.normalise_phone(raw), "+8801716252221", raw)

    def test_rejects_non_mobile(self):
        for raw in ("", "12345", "01216252221", "+8801716", "abc"):
            self.assertIsNone(c.normalise_phone(raw), raw)


class DateTests(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(c.parse_date("2026-12-20"), (date(2026, 12, 20), False))
        self.assertEqual(c.parse_date("07/12/2026"), (date(2026, 12, 7), True))   # day first
        self.assertEqual(c.parse_date("4 Dec 2026"), (date(2026, 12, 4), True))

    def test_impossible_date_is_not_repaired(self):
        self.assertEqual(c.parse_date("31/11/2026"), (None, False))
        self.assertEqual(c.parse_date("2026-02-30"), (None, False))
        self.assertEqual(c.parse_date("soon"), (None, False))


class CleaningTests(unittest.TestCase):
    def test_clean_row_is_usable(self):
        r = run([row()])
        o = r.orders[0]
        self.assertFalse(o.locked)
        self.assertEqual((o.tenant, o.order_id, o.qty, o.total_bdt), ("aurora", "ORD-1000", 2, 2900))

    def test_same_order_id_in_two_tenants_are_two_orders(self):
        r = run([row(), row(tenant="bytekart", item="Power bank", total="3200", phone="01722175294")])
        self.assertEqual(len(r.orders), 2)
        self.assertEqual(c.build_report(r)["order_id_collisions"]["ids_used_by_more_than_one_tenant"], 1)
        self.assertEqual(r.lookup("aurora", "ORD-1000").item, "Cotton kurti")
        self.assertEqual(r.lookup("bytekart", "ORD-1000").item, "Power bank")

    def test_exact_duplicate_removed_and_reported(self):
        r = run([row(), row()])
        self.assertEqual(len(r.orders), 1)
        self.assertEqual(len(r.removed_duplicates), 1)
        self.assertFalse(r.orders[0].locked)

    def test_conflicting_duplicate_locks_and_reports(self):
        r = run([row(total="2900"), row(total="4350", qty="3")])
        self.assertEqual(len(r.orders), 1)
        self.assertIn(c.Q_CONFLICT, r.orders[0].quarantine)
        self.assertEqual([x.reason for x in r.rejected], [c.REJ_CONFLICT])

    def test_negative_total_is_locked_and_not_repaired(self):
        r = run([row(order_id="ORD-1005", item="Jamdani saree", qty="2", total="-13600")])
        o = r.orders[0]
        self.assertTrue(o.locked)
        self.assertIn(c.Q_NEGATIVE_TOTAL, o.quarantine)
        self.assertIsNone(o.total_bdt)                      # never silently fixed
        self.assertEqual(o.suggested["total_bdt"], 13600)   # offered for a human only

    def test_blank_status_locks(self):
        o = run([row(status="")]).orders[0]
        self.assertTrue(o.locked)
        self.assertIn(c.Q_NO_STATUS, o.quarantine)
        self.assertIsNone(o.status)

    def test_impossible_date_locks(self):
        o = run([row(dt="31/11/2026")]).orders[0]
        self.assertIn(c.Q_BAD_DATE, o.quarantine)
        self.assertIsNone(o.order_date)

    def test_unknown_tenant_and_bad_phone_are_rejected(self):
        r = run([row(tenant="mystery"), row(order_id="ORD-1001", phone="123")])
        self.assertEqual(r.orders, [])
        self.assertEqual({x.reason for x in r.rejected}, {c.REJ_TENANT, c.REJ_PHONE})

    def test_total_mismatch_against_catalog_price_locks(self):
        good = [row(order_id=f"ORD-{1000 + i}", phone=f"0171625222{i}") for i in range(4)]
        bad = row(order_id="ORD-1099", total="9999")
        r = run(good + [bad])
        self.assertEqual(r.catalog["aurora|Cotton kurti"], 1450)
        o = r.lookup("aurora", "ORD-1099")
        self.assertIn(c.Q_TOTAL_MISMATCH, o.quarantine)
        self.assertEqual(o.suggested["total_bdt"], 2900)

    def test_normalising_formats_is_recorded_as_a_fix(self):
        o = run([row(phone="01716-252221", dt="4 Dec 2026")]).orders[0]
        self.assertIn(c.FIXED_PHONE, o.fixes)
        self.assertIn(c.FIXED_DATE, o.fixes)
        self.assertFalse(o.locked)

    def test_by_phone_never_crosses_tenants(self):
        r = run([row(), row(order_id="ORD-2000", tenant="bytekart", item="Power bank", total="3200")])
        phone = "+8801716252221"
        self.assertEqual([o.tenant for o in r.by_phone("aurora", phone)], ["aurora"])
        self.assertEqual([o.tenant for o in r.by_phone("greenleaf", phone)], [])

    def test_wrong_columns_fail_loudly(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "o.csv"
            p.write_text("a,b\n1,2\n")
            with self.assertRaises(ValueError):
                c.clean_orders(p)


if __name__ == "__main__":
    unittest.main()
