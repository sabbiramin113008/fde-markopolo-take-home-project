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
        self.app = create_app(db_path=str(d / "t.db"), orders_csv=str(d / "orders.csv"), start_worker=False,
                              payments_url="http://127.0.0.1:9", approver_keys="ann:ann-key-0123456789ab:aurora,bob:bob-key-0123456789abc:greenleaf")
        self.key = {"X-Approver-Key": "ann-key-0123456789ab"}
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
        self.assertEqual(self.client.get("/events/e05", headers=self.key).json()["status"], "done")

    def test_conflict_is_409_and_invalid_is_422(self):
        self.client.post("/webhook", json=event("e01", 1))
        self.assertEqual(self.client.post("/webhook", json=event("e01", 1, text="changed")).status_code, 409)
        self.assertEqual(self.client.post("/webhook", json={"event_id": "x"}).status_code, 422)
        self.assertEqual(self.client.post("/webhook", content=b"not json").status_code, 422)

    def test_unknown_event_is_404(self):
        self.assertEqual(self.client.get("/events/nope", headers=self.key).status_code, 404)

    def test_reading_an_event_needs_an_approver_key_for_its_brand(self):
        self.client.post("/webhook", json=event("e01", 1, text="where is ORD-2001?"))
        self.assertEqual(self.client.get("/events/e01").status_code, 401)                       # no key
        self.assertEqual(self.client.get("/events/e01", headers={"X-Approver-Key": "wrong-key-0123456789"}).status_code, 401)
        self.assertEqual(self.client.get("/events/e01", headers={"X-Approver-Key": "bob-key-0123456789abc"}).status_code, 404)  # other brand
        ok = self.client.get("/events/e01", headers=self.key)
        self.assertEqual(ok.status_code, 200)
        self.assertIn("Jamdani", ok.json()["reply"])

    def test_other_brand_sees_no_orders_for_same_phone(self):
        r = self.client.post("/webhook", json=event("g1", 1, tenant="greenleaf", text="where is ORD-2001?"))
        self.assertEqual(r.json()["decision"]["outcome"], "no_order")
        self.assertNotIn("Jamdani", r.json()["reply"])


@unittest.skipUnless(HAVE, "install with: pip install -e '.[dev]'")
class BackgroundWorkerTests(unittest.TestCase):
    def test_worker_releases_a_held_message_when_the_customer_does_not_write_again(self):
        import time
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            with open(d / "orders.csv", "w", newline="") as f:
                csv.writer(f).writerows([HEADER])
            app = create_app(db_path=str(d / "t.db"), orders_csv=str(d / "orders.csv"), hold_seconds=0.5,
                             start_worker=True, payments_url="http://127.0.0.1:9", approver_keys="ann:ann-key-0123456789ab")
            with TestClient(app) as c:
                r = c.post("/webhook", json=event("late", 2))             # seq 1 never arrives
                self.assertEqual(r.status_code, 202)
                for _ in range(40):
                    if app.state.pipeline.get("late")["status"] == "done":
                        break
                    time.sleep(0.25)
                self.assertEqual(app.state.pipeline.get("late")["status"], "done")


@unittest.skipUnless(HAVE, "install with: pip install -e '.[dev]'")
class WebhookGuardTests(unittest.TestCase):
    def make(self, tmp, **env):
        import hashlib  # noqa: F401
        d = Path(tmp)
        with open(d / "orders.csv", "w", newline="") as f:
            csv.writer(f).writerows([HEADER])
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v) for k, v in old.items()])
        return create_app(db_path=str(d / "t.db"), orders_csv=str(d / "orders.csv"), start_worker=False)

    def test_signature_is_required_when_a_secret_is_set(self):
        import hashlib
        import hmac
        import json
        with tempfile.TemporaryDirectory() as tmp:
            with TestClient(self.make(tmp, FDE_WEBHOOK_SECRET="s3cret-value")) as c:
                body = json.dumps(event("g1", 1)).encode()
                self.assertEqual(c.post("/webhook", content=body).status_code, 401)
                self.assertEqual(c.post("/webhook", content=body, headers={"X-FDE-Signature": "sha256=bad"}).status_code, 401)
                good = "sha256=" + hmac.new(b"s3cret-value", body, hashlib.sha256).hexdigest()
                ok = c.post("/webhook", content=body, headers={"X-FDE-Signature": good, "content-type": "application/json"})
                self.assertEqual(ok.status_code, 200)
                other = json.dumps(event("g2", 2)).encode()                  # signature of a different body
                self.assertEqual(c.post("/webhook", content=other, headers={"X-FDE-Signature": good}).status_code, 401)

    def test_no_secret_means_no_signature_needed(self):
        with tempfile.TemporaryDirectory() as tmp:
            with TestClient(self.make(tmp)) as c:
                self.assertEqual(c.post("/webhook", json=event("g1", 1)).status_code, 200)

    def test_one_address_cannot_flood_the_webhook(self):
        with tempfile.TemporaryDirectory() as tmp:
            with TestClient(self.make(tmp, FDE_WEBHOOK_RATE="5")) as c:
                codes = [c.post("/webhook", json=event(f"r{i}", i + 1)).status_code for i in range(7)]
                self.assertEqual(codes[:5], [200] * 5)
                self.assertEqual(codes[5:], [429, 429])


if __name__ == "__main__":
    unittest.main()
