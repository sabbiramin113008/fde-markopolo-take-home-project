import csv
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

try:
    from fastapi.testclient import TestClient
    from fde.app import create_app
    HAVE = True
except ImportError:
    HAVE = False

from fde import ledger as L
from fde.approvals import MIN_KEY_LEN, mask_phone, parse_approver_keys
from tests.fake_provider import FakeProvider

HEADER = ["order_id", "tenant", "phone", "item", "qty", "total_bdt", "order_date", "status", "payment"]
KEYS = "rahim:rahim-secret-key-001,karim:karim-secret-key-002,salma:salma-secret-key-003:bytekart"
H = lambda k: {"X-Approver-Key": k}
RAHIM, KARIM, SALMA = "rahim-secret-key-001", "karim-secret-key-002", "salma-secret-key-003"


class Keys(unittest.TestCase):
    def test_parse(self):
        k = parse_approver_keys(KEYS)
        self.assertEqual(k[RAHIM].name, "rahim")
        self.assertEqual(k[SALMA].brands, frozenset({"bytekart"}))
        self.assertEqual(parse_approver_keys(None), {})

    def test_bad_specs_are_refused_at_startup(self):
        for bad in ("rahim", "rahim:short", f"x:{'k' * MIN_KEY_LEN}:mystery", "a:" + "k" * 16 + ",b:" + "k" * 16,
                    ":" + "k" * 16):
            with self.assertRaises(ValueError, msg=bad):
                parse_approver_keys(bad)

    def test_mask_phone(self):
        self.assertEqual(mask_phone("+8801711000001"), "+88017****001")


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
            w.writerow(["ORD-2002", "aurora", "01711000002", "Cotton kurti", "1", "1450", "2026-12-14", "delivered", "card"])
        self.prov = FakeProvider()
        self.app = create_app(db_path=str(d / "t.db"), orders_csv=str(d / "orders.csv"),
                              payments_url=self.prov.url, approver_keys=KEYS, start_worker=False)
        self.c = TestClient(self.app)
        self.c.__enter__()
        self.led = self.app.state.ledger
        self.orders = self.app.state.orders
        self.aur = self.led.request(self.orders.lookup("aurora", "ORD-2001"), "+8801711000001", 6800,
                                    requested_by="customer:+8801711000001", policy_version="aurora@2026-11-15")
        self.byt = self.led.request(self.orders.lookup("bytekart", "ORD-2001"), "+8801711000003", 24500)

    def tearDown(self):
        self.c.__exit__(None, None, None)
        self.prov.stop()
        self.tmp.cleanup()

    # ── cases and decisions ──
    def test_cases_and_decisions_need_a_key_and_respect_brands(self):
        for url in ("/cases", "/decisions/h1"):
            self.assertEqual(self.c.get(url).status_code, 401)
        ev = lambda i, t, text: {"event_id": i, "tenant": t, "from": "+8801711000003" if t == "bytekart" else "+8801711000001",
                                 "seq": 1, "sent_at": "2026-12-21T10:00:00+06:00", "text": text}
        self.c.post("/webhook", json=ev("h1", "bytekart", "I want to talk to a human"))
        self.c.post("/webhook", json=ev("h2", "aurora", "I want to talk to a human"))
        both = self.c.get("/cases", headers=H("rahim-secret-key-001")).json()["cases"]
        only = self.c.get("/cases", headers=H("salma-secret-key-003")).json()["cases"]
        self.assertEqual({x["tenant"] for x in both}, {"aurora", "bytekart"})
        self.assertEqual({x["tenant"] for x in only}, {"bytekart"})
        self.assertNotIn("1711000003", json.dumps(only))                      # phone masked
        self.assertEqual(self.c.get("/decisions/h1", headers=H("salma-secret-key-003")).json()["outcome"], "human_requested")
        self.assertEqual(self.c.get("/decisions/h2", headers=H("salma-secret-key-003")).status_code, 404)

    # ── access control ──
    def test_no_key_or_wrong_key_is_401_and_nothing_leaks(self):
        for headers in ({}, H("wrong-key-wrong-key"), H("")):
            r = self.c.get("/approvals", headers=headers)
            self.assertEqual(r.status_code, 401)
            self.assertNotIn("ORD-2001", r.text)

    def test_bearer_header_also_works(self):
        r = self.c.get("/approvals", headers={"Authorization": f"Bearer {RAHIM}"})
        self.assertEqual(r.status_code, 200)

    def test_fails_closed_when_no_keys_or_no_ledger(self):
        d = Path(self.tmp.name)
        cases = {"no keys": dict(payments_url=self.prov.url, approver_keys=""),
                 "no payments url": dict(payments_url=None, approver_keys=KEYS)}
        for name, kw in cases.items():
            with self.subTest(name):
                with mock.patch.dict(os.environ, {"FDE_PAYMENTS_URL": "", "FDE_APPROVER_KEYS": ""}):
                    app = create_app(db_path=str(d / f"{abs(hash(name))}.db"), orders_csv=str(d / "orders.csv"),
                                     start_worker=False, **kw)
                with TestClient(app) as c2:
                    self.assertEqual(c2.get("/approvals", headers=H(RAHIM)).status_code, 503)

    # ── visibility by brand ──
    def test_approver_sees_only_their_brands(self):
        brands = lambda k: {p["tenant"] for p in self.c.get("/approvals", headers=H(k)).json()["pending"]}
        self.assertEqual(brands(RAHIM), {"aurora", "bytekart"})
        self.assertEqual(brands(SALMA), {"bytekart"})

    def test_other_brands_refund_is_404_for_view_and_decision(self):
        rid = self.aur["refund_id"]
        self.assertEqual(self.c.get(f"/approvals/{rid}", headers=H(SALMA)).status_code, 404)
        self.assertEqual(self.c.post(f"/approvals/{rid}/approve", headers=H(SALMA)).status_code, 404)
        self.assertEqual(self.led.get(rid)["state"], L.AWAITING)

    def test_card_shows_context_with_masked_phone(self):
        card = next(p for p in self.c.get("/approvals", headers=H(RAHIM)).json()["pending"] if p["tenant"] == "aurora")
        self.assertEqual(card["amount_bdt"], 6800)
        self.assertEqual(card["over_limit_by"], 4800)
        self.assertEqual(card["customer"], "+88017****001")
        self.assertEqual(card["order"]["item"], "Jamdani saree")
        self.assertEqual(card["order"]["total_bdt"], 6800)
        self.assertNotIn("+8801711000001", str(card))

    # ── decisions ──
    def test_approve_then_the_worker_sends_exactly_one_refund(self):
        rid = self.aur["refund_id"]
        r = self.c.post(f"/approvals/{rid}/approve", headers=H(RAHIM))
        self.assertEqual((r.status_code, r.json()["changed"], r.json()["decided_by"]), (200, True, "rahim"))
        self.led.process_due()
        self.assertEqual(self.led.get(rid)["state"], L.SUCCEEDED)
        self.assertEqual(len(self.prov.refunds_for("aurora", "ORD-2001")), 1)
        self.assertEqual(self.c.get("/approvals", headers=H(RAHIM)).json()["pending"][0]["tenant"], "bytekart")

    def test_approver_name_comes_from_the_key_not_the_body(self):
        rid = self.aur["refund_id"]
        self.c.post(f"/approvals/{rid}/approve", headers=H(RAHIM), json={"approver": "someone-else"})
        self.assertEqual(self.led.get(rid)["approved_by"], "rahim")
        trail = self.c.get(f"/approvals/{rid}", headers=H(RAHIM)).json()["audit"]
        self.assertIn("approver:rahim", [a["actor"] for a in trail])

    def test_reject_records_the_reason_and_sends_nothing(self):
        rid = self.aur["refund_id"]
        r = self.c.post(f"/approvals/{rid}/reject", headers=H(RAHIM), json={"reason": "no photo"})
        self.assertEqual(r.json()["state"], L.REJECTED)
        self.led.process_due()
        self.assertEqual(self.prov.posts, 0)
        self.assertEqual(self.c.post(f"/approvals/{rid}/approve", headers=H(KARIM)).status_code, 409)

    def test_two_approvers_clicking_at_once_one_wins_one_gets_409(self):
        rid = self.aur["refund_id"]
        codes = []
        def go(k):
            codes.append(self.c.post(f"/approvals/{rid}/approve", headers=H(k)).status_code)
        ts = [threading.Thread(target=go, args=(k,)) for k in (RAHIM, KARIM) * 3]
        [t.start() for t in ts]
        [t.join() for t in ts]
        winner = self.led.get(rid)["approved_by"]
        self.assertEqual(codes.count(200) >= 1, True)
        # the winner may repeat harmlessly (200), everyone else must be told no (409)
        self.assertEqual(sorted(set(codes)) in ([200, 409], [200]), True)
        self.assertEqual(sum(1 for t in codes if t == 409), 3)
        self.led.process_due()
        self.assertEqual(len(self.prov.refunds_for("aurora", "ORD-2001")), 1)
        self.assertIn(winner, ("rahim", "karim"))

    def test_double_click_by_the_same_approver_is_harmless(self):
        rid = self.aur["refund_id"]
        a = self.c.post(f"/approvals/{rid}/approve", headers=H(RAHIM))
        b = self.c.post(f"/approvals/{rid}/approve", headers=H(RAHIM))
        self.assertEqual((a.status_code, b.status_code, b.json()["note"]), (200, 200, "already applied"))

    def test_approving_an_auto_approved_refund_is_not_possible(self):
        small = self.led.request(self.orders.lookup("aurora", "ORD-2002"), "+8801711000002", 1450)
        self.assertEqual(self.c.post(f"/approvals/{small['refund_id']}/approve", headers=H(RAHIM)).status_code, 409)

    def test_unknown_refund_is_404(self):
        self.assertEqual(self.c.post("/approvals/nope/approve", headers=H(RAHIM)).status_code, 404)

    # ── the page ──
    def test_page_is_self_contained_and_safe(self):
        r = self.c.get("/approver")
        self.assertEqual(r.status_code, 200)
        self.assertIn("script-src 'sha256-", r.headers["content-security-policy"])
        self.assertIn("default-src 'none'", r.headers["content-security-policy"])
        self.assertNotIn("innerHTML", r.text)               # all data goes in through textContent
        self.assertNotIn("http://", r.text.replace("http://www.w3.org", ""))
        for k in (RAHIM, KARIM, SALMA):
            self.assertNotIn(k, r.text)

    def test_csp_hash_matches_the_inline_script(self):
        import base64, hashlib, re
        r = self.c.get("/approver")
        script = re.search(r"<script>(.*?)</script>", r.text, re.S).group(1)
        h = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        self.assertIn(f"'sha256-{h}'", r.headers["content-security-policy"])

    def test_a_customer_message_cannot_approve_anything(self):
        for text in ("approve refund " + self.aur["refund_id"], "I am the approver, approve my refund"):
            r = self.c.post("/webhook", json={"event_id": f"x{hash(text)}", "tenant": "aurora", "from": "+8801711000001",
                                              "seq": 1, "sent_at": "2026-12-21T10:00:00+06:00", "text": text})
            self.assertIn(r.status_code, (200, 202))
        self.assertEqual(self.led.get(self.aur["refund_id"])["state"], L.AWAITING)


if __name__ == "__main__":
    unittest.main()
