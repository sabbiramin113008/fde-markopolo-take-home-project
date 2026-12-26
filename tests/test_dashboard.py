import csv
import json
import tempfile
import unittest
from pathlib import Path

try:
    from fastapi.testclient import TestClient
    from fde.app import create_app
    HAVE = True
except ImportError:
    HAVE = False

from fde.dashboard import alerts_for, limits
from tests.fake_provider import FakeProvider
from tests.test_approvals import HEADER, KEYS, H, RAHIM, SALMA

BASE = dict(messages=50, model_read=40, degraded=0, cost_usd_per_message=0.0001, latency_ms_p50=900, latency_ms_p95=1300,
            failed=0, pending_approvals=0, oldest_pending_seconds=0)
LIM = {"cost_per_message": 0.005, "latency_p95_ms": 5000, "degraded_rate": 0.10, "pending_age_seconds": 4 * 3600}


def codes(**over):
    return {a["code"] for a in alerts_for({**BASE, **over}, LIM)}


class Alerts(unittest.TestCase):
    def test_healthy_brand_has_no_alerts(self):
        self.assertEqual(codes(), set())

    def test_cost(self):
        self.assertIn("cost_over_limit", codes(cost_usd_per_message=0.0051))
        self.assertIn("cost_near_limit", codes(cost_usd_per_message=0.0045))
        self.assertNotIn("cost_near_limit", codes(cost_usd_per_message=0.0030))

    def test_rates_need_a_sample(self):
        self.assertIn("model_degraded", codes(messages=50, degraded=10))
        self.assertEqual(codes(messages=5, degraded=5, latency_ms_p95=9000), set())      # 5 messages is too few to judge

    def test_slow_failed_and_waiting(self):
        self.assertIn("slow", codes(latency_ms_p95=6000))
        self.assertIn("refund_failed", codes(failed=1))
        self.assertIn("approval_waiting", codes(pending_approvals=1, oldest_pending_seconds=5 * 3600))
        self.assertNotIn("approval_waiting", codes(pending_approvals=1, oldest_pending_seconds=600))

    def test_reconcile_mismatch_is_critical(self):
        lv = {a["code"]: a["level"] for a in alerts_for({**BASE, "reconcile_problems": 1}, LIM)}
        self.assertEqual(lv, {"reconcile_mismatch": "critical"})
        self.assertEqual(codes(reconcile_problems=0), set())

    def test_levels(self):
        lv = {a["code"]: a["level"] for a in alerts_for({**BASE, "failed": 2, "latency_ms_p95": 9000}, LIM)}
        self.assertEqual(lv, {"refund_failed": "critical", "slow": "warning"})


@unittest.skipUnless(HAVE, "install with: pip install -e '.[dev]'")
class Api(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        with open(d / "orders.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(HEADER)
            w.writerow(["ORD-2001", "aurora", "01711000001", "Jamdani saree", "1", "6800", "2026-12-12", "delivered", "bKash"])
            w.writerow(["ORD-2001", "bytekart", "01711000003", "27-inch monitor", "1", "24500", "2026-12-15", "shipped", "card"])
        self.prov = FakeProvider()
        self.app = create_app(db_path=str(d / "t.db"), orders_csv=str(d / "orders.csv"),
                              payments_url=self.prov.url, approver_keys=KEYS, start_worker=False)
        self.c = TestClient(self.app)
        self.c.__enter__()
        led, orders = self.app.state.ledger, self.app.state.orders
        led.request(orders.lookup("aurora", "ORD-2001"), "+8801711000001", 6800, requested_by="customer:+8801711000001")
        led.request(orders.lookup("bytekart", "ORD-2001"), "+8801711000003", 24500)

    def tearDown(self):
        self.c.__exit__(None, None, None)
        self.prov.stop()
        self.tmp.cleanup()

    def test_needs_a_key(self):
        self.assertEqual(self.c.get("/dashboard/data").status_code, 401)
        self.assertEqual(self.c.get("/dashboard/data", headers=H("wrong-key-wrong-key")).status_code, 401)

    def test_page_is_public_but_holds_no_data(self):
        r = self.c.get("/dashboard")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("ORD-2001", r.text)
        script_src = [x for x in r.headers["content-security-policy"].split(";") if "script-src" in x][0]
        self.assertIn("sha256-", script_src)
        self.assertNotIn("unsafe-inline", script_src)
        self.assertIn("frame-ancestors 'none'", r.headers["content-security-policy"])

    def test_shows_pending_approvals_per_brand(self):
        d = self.c.get("/dashboard/data", headers=H(RAHIM)).json()
        self.assertEqual(set(d["brands"]), {"aurora", "bytekart", "greenleaf"})
        self.assertEqual(d["brands"]["aurora"]["pending_approvals"], 1)
        self.assertEqual(d["brands"]["bytekart"]["pending_approvals"], 1)
        self.assertEqual(d["brands"]["greenleaf"]["pending_approvals"], 0)

    def test_approver_sees_only_their_brand(self):
        d = self.c.get("/dashboard/data", headers=H(SALMA)).json()
        self.assertEqual(set(d["brands"]), {"bytekart"})
        self.assertNotIn("aurora", json.dumps(d))

    def test_counts_messages_and_handovers(self):
        ev = {"event_id": "h1", "tenant": "bytekart", "from": "+8801711000003", "seq": 1,
              "sent_at": "2026-12-21T10:00:00+06:00", "text": "I want to talk to a human"}
        self.c.post("/webhook", json=ev)
        b = self.c.get("/dashboard/data", headers=H(RAHIM)).json()["brands"]
        self.assertEqual((b["bytekart"]["messages"], b["bytekart"]["open_cases"]), (1, 1))
        self.assertEqual(b["aurora"]["messages"], 0)

    def test_limits_read_environment(self):
        self.assertEqual(limits()["cost_per_message"], 0.005)


if __name__ == "__main__":
    unittest.main()
