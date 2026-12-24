import csv
import tempfile
import unittest
from pathlib import Path

try:
    from fastapi.testclient import TestClient
    from fde.app import create_app
    HAVE = True
except ImportError:
    HAVE = False

HEADER = ["order_id", "tenant", "phone", "item", "qty", "total_bdt", "order_date", "status", "payment"]


@unittest.skipUnless(HAVE, "install with: pip install -e '.[dev]'")
class DemoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        with open(d / "o.csv", "w", newline="") as f:
            w = csv.writer(f); w.writerow(HEADER)
            w.writerow(["ORD-2001", "aurora", "01711000001", "Jamdani saree", "1", "6800", "2026-12-12", "delivered", "bKash"])
            w.writerow(["ORD-2005", "bytekart", "01711000003", "Keyboard", "1", "2500", "2026-12-20", "placed", "COD"])
        self.app = create_app(db_path=str(d / "main.db"), orders_csv=str(d / "o.csv"), start_worker=False)
        self.c = TestClient(self.app)
        self.c.__enter__()

    def tearDown(self):
        self.c.__exit__(None, None, None)
        self.tmp.cleanup()

    def chat(self, tenant, text, persona="customer"):
        return self.c.post("/demo/chat", json={"tenant": tenant, "persona": persona, "text": text})

    def test_landing_page_is_served_with_a_strict_csp(self):
        r = self.c.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/html", r.headers["content-type"])
        csp = r.headers["content-security-policy"]
        self.assertIn("default-src 'none'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("innerHTML", r.text)

    def test_many_messages_in_a_row_all_get_answered_in_order(self):
        for i in range(4):
            j = self.chat("aurora", "where is ORD-2001?").json()
            self.assertEqual(j["status"], "done")
            self.assertIn("Jamdani", j["reply"])

    def test_a_stranger_learns_nothing(self):
        j = self.chat("aurora", "where is ORD-2001?", persona="stranger").json()
        self.assertEqual(j["decision"]["outcome"], "no_order")
        self.assertNotIn("Jamdani", j["reply"])

    def test_demo_changes_never_touch_the_main_service(self):
        self.assertEqual(self.chat("bytekart", "cancel ORD-2005").json()["decision"]["outcome"], "cancel_done")
        main = self.app.state.store
        order = self.app.state.orders.lookup("bytekart", "ORD-2005")
        self.assertEqual(main.effective_status(order), "placed")        # the real store is untouched
        self.assertNotEqual(self.app.state.demo.pipeline.db_path, self.app.state.pipeline.db_path)
        self.assertIsNone(self.app.state.demo.pipeline.handler.__self__.ledger)   # the demo cannot move money

    def test_reset_restores_the_demo(self):
        self.chat("bytekart", "cancel ORD-2005")
        self.assertEqual(self.chat("bytekart", "cancel ORD-2005").json()["decision"]["outcome"], "cancel_already")
        self.c.post("/demo/reset")
        self.assertEqual(self.chat("bytekart", "cancel ORD-2005").json()["decision"]["outcome"], "cancel_done")

    def test_input_is_checked(self):
        self.assertEqual(self.chat("nope", "hi").status_code, 422)
        self.assertEqual(self.chat("aurora", "").status_code, 422)
        self.assertEqual(self.chat("aurora", "x" * 501).status_code, 422)
        self.assertEqual(self.chat("aurora", "hi", persona="admin").status_code, 422)
        self.assertEqual(self.c.post("/demo/chat", content=b"nope").status_code, 422)

    def test_rate_limit(self):
        codes = [self.chat("aurora", "hello").status_code for _ in range(32)]
        self.assertEqual(codes[:30], [200] * 30)
        self.assertEqual(codes[30:], [429, 429])


if __name__ == "__main__":
    unittest.main()
