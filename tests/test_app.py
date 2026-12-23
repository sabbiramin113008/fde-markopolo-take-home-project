import csv
import os
import tempfile
import unittest
from pathlib import Path

try:
    from fastapi.testclient import TestClient
    from fde.app import create_app
    HAVE = True
except ImportError:  # fastapi or httpx not installed
    HAVE = False

HEADER = ["order_id", "tenant", "phone", "item", "qty", "total_bdt", "order_date", "status", "payment"]


def event(event_id, seq, **kw):
    return {"event_id": event_id, "tenant": "aurora", "from": "+8801711000001", "seq": seq,
            "sent_at": "2026-12-21T10:00:00+06:00", "text": "hello", **kw}


@unittest.skipUnless(HAVE, "install with: pip install -e '.[dev]'")
class AppTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        with open(d / "orders.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(HEADER)
            w.writerow(["ORD-2001", "aurora", "01711000001", "Jamdani saree", "1", "6800",
                        "2026-12-12", "delivered", "bKash"])
        self.app = create_app(db_path=str(d / "t.db"), orders_csv=str(d / "orders.csv"))
        self.client = TestClient(self.app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.tmp.cleanup()

    def test_health(self):
        r = self.client.get("/health")
        self.assertEqual((r.status_code, r.json()["orders_loaded"]), (200, 1))

    def test_webhook_handles_and_repeats(self):
        a = self.client.post("/webhook", json=event("e01", 1))
        b = self.client.post("/webhook", json=event("e01", 1))
        self.assertEqual((a.status_code, b.status_code), (200, 200))
        self.assertEqual(a.json()["decision"]["outcome"], "clarify")
        self.assertTrue(b.json()["duplicate"])

    def test_held_is_202_and_fetchable_after_release(self):
        r = self.client.post("/webhook", json=event("e05", 2))
        self.assertEqual((r.status_code, r.json()["status"]), (202, "held"))
        self.client.post("/webhook", json=event("e04", 1))
        self.assertEqual(self.client.get("/events/e05").json()["status"], "done")

    def test_conflict_is_409_and_invalid_is_422(self):
        self.client.post("/webhook", json=event("e01", 1))
        self.assertEqual(self.client.post("/webhook", json=event("e01", 1, text="changed")).status_code, 409)
        self.assertEqual(self.client.post("/webhook", json={"event_id": "x"}).status_code, 422)
        self.assertEqual(self.client.post("/webhook", content=b"not json").status_code, 422)

    def test_unknown_event_is_404(self):
        self.assertEqual(self.client.get("/events/nope").status_code, 404)

    def test_other_brand_sees_no_orders_for_same_phone(self):
        r = self.client.post("/webhook", json=event("g1", 1, tenant="greenleaf", text="where is ORD-2001?"))
        self.assertEqual(r.json()["decision"]["outcome"], "no_order")
        self.assertNotIn("Jamdani", r.json()["reply"])


if __name__ == "__main__":
    unittest.main()
