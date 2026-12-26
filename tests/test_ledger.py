import tempfile
import threading
import unittest
from pathlib import Path

from fde import ledger as L
from fde.cleaning import Order
from fde.payments import PaymentClient
from tests.fake_provider import FakeProvider

PHONE = "+8801711000001"


def order(order_id="ORD-2001", tenant="aurora", total=6800, phone=PHONE, locked=False):
    return Order(tenant=tenant, order_id=order_id, phone=phone, item="Jamdani saree", qty=1,
                 total_bdt=total, order_date=None, status="delivered", payment="bKash",
                 quarantine=["status_missing"] if locked else [])


class Base(unittest.TestCase):
    script = []
    timeout = 2.0

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "l.db")
        self.prov = FakeProvider(self.script)
        self.now = [1000.0]
        self.led = self.make()

    def make(self, **kw):
        return L.RefundLedger(self.db, PaymentClient(self.prov.url, timeout=self.timeout),
                              clock=lambda: self.now[0], backoff=lambda n: 1.0, **kw)

    def tearDown(self):
        self.prov.stop()
        self.tmp.cleanup()

    def run_until_done(self, rid, rounds=20):
        for _ in range(rounds):
            self.led.process_due()
            if self.led.get(rid)["state"] in (L.SUCCEEDED, L.FAILED, L.REVIEW, L.REJECTED):
                break
            self.now[0] += 2
        return self.led.get(rid)


class ReconcileRecording(Base):
    def test_a_duplicate_at_the_provider_is_recorded_once_and_counted_per_brand(self):
        r = self.led.request(order(total=1450), PHONE, 1450)
        self.run_until_done(r["refund_id"])
        self.assertEqual(self.led.reconcile_and_record(), [])
        self.assertEqual(self.led.reconcile_problems("aurora"), 0)
        # The provider now holds a second refund for the same order (the 18 December pattern).
        self.prov.done.append({"tenant": "aurora", "order_id": "ORD-2001", "amount_bdt": 1450, "refund_id": "extra"})
        found = self.led.reconcile_and_record()
        self.assertEqual([p["problem"] for p in found], ["duplicate_at_provider"])
        self.assertEqual(self.led.reconcile_problems("aurora"), 1)
        self.assertEqual(self.led.reconcile_problems("bytekart"), 0)
        self.led.reconcile_and_record()                      # a second run must not write the same finding again
        events = [a["event"] for a in self.led.audit(r["refund_id"])]
        self.assertEqual(events.count("reconcile_problem"), 1)

    def test_a_paid_refund_the_provider_does_not_know_is_flagged(self):
        r = self.led.request(order(total=1450), PHONE, 1450)
        self.run_until_done(r["refund_id"])
        self.prov.done.clear()
        self.assertEqual([p["problem"] for p in self.led.reconcile_and_record()], ["ledger_says_paid_provider_has_none"])


class RequestRules(Base):
    def test_small_refund_is_auto_approved_and_sent_once(self):
        r = self.led.request(order(total=1450), PHONE, 1450)
        self.assertEqual(r["state"], L.APPROVED)
        self.assertEqual(self.run_until_done(r["refund_id"])["state"], L.SUCCEEDED)
        self.assertEqual(len(self.prov.refunds_for("aurora", "ORD-2001")), 1)

    def test_exactly_the_limit_is_auto_and_one_taka_more_needs_a_human(self):
        self.assertEqual(self.led.request(order("ORD-1", total=2000), PHONE, 2000)["state"], L.APPROVED)
        self.assertEqual(self.led.request(order("ORD-2", total=2001), PHONE, 2001)["state"], L.AWAITING)

    def test_large_refund_is_never_sent_before_approval(self):
        r = self.led.request(order(), PHONE, 6800)
        self.assertEqual(r["state"], L.AWAITING)
        self.led.process_due()
        self.assertEqual(self.prov.posts, 0)
        self.assertEqual(self.led.get(r["refund_id"])["state"], L.AWAITING)

    def test_asking_twice_for_the_same_order_gives_the_same_refund(self):
        a = self.led.request(order(), PHONE, 6800)
        b = self.led.request(order(), PHONE, 6800)            # e02 after e01
        self.assertTrue(b["duplicate"])
        self.assertEqual(a["refund_id"], b["refund_id"])
        self.assertEqual(len(self.led.for_order("aurora", "ORD-2001")), 1)

    def test_duplicate_with_a_different_amount_is_flagged_not_created(self):
        self.led.request(order(), PHONE, 6800)
        b = self.led.request(order(), PHONE, 100)
        self.assertTrue(b["duplicate"])
        self.assertFalse(b["same_amount"])
        self.assertEqual(len(self.led.for_order("aurora", "ORD-2001")), 1)

    def test_database_itself_refuses_a_second_live_refund(self):
        self.led.request(order(), PHONE, 6800)
        with self.led._db() as c, self.assertRaises(Exception):
            c.execute("INSERT INTO refunds (refund_id,tenant,order_id,customer_phone,amount_bdt,idempotency_key,"
                      "state,requested_by,created_at,updated_at) VALUES ('x','aurora','ORD-2001','+1',5,'k2',"
                      "'approved','t',0,0)")

    def test_refusals(self):
        cases = [(order(locked=True), PHONE, 100, "order_locked"),
                 (order(), "+8801799999999", 100, "not_your_order"),
                 (order(), PHONE, 6801, "exceeds_order_total"),
                 (order(), PHONE, 0, "amount_invalid"),
                 (order(), PHONE, -5, "amount_invalid"),
                 (order(), PHONE, True, "amount_invalid"),
                 (order(), PHONE, 12.5, "amount_invalid")]
        for o, ph, amt, code in cases:
            with self.assertRaises(L.RefundRefused, msg=code) as cm:
                self.led.request(o, ph, amt)
            self.assertEqual(cm.exception.code, code)
        self.assertEqual(self.prov.posts, 0)

    def test_same_order_id_in_two_brands_are_two_refunds(self):
        a = self.led.request(order(tenant="aurora", total=1000), PHONE, 1000)
        b = self.led.request(order(tenant="bytekart", total=1000), PHONE, 1000)
        self.assertNotEqual(a["refund_id"], b["refund_id"])


class Approval(Base):
    def test_approve_then_send(self):
        r = self.led.request(order(), PHONE, 6800)
        a = self.led.approve(r["refund_id"], "rahim")
        self.assertTrue(a["changed"])
        self.assertEqual(self.run_until_done(r["refund_id"])["state"], L.SUCCEEDED)
        self.assertEqual(self.led.get(r["refund_id"])["approved_by"], "rahim")

    def test_reject_is_final_and_nothing_is_sent(self):
        r = self.led.request(order(), PHONE, 6800)
        self.led.reject(r["refund_id"], "rahim", "no photo")
        self.led.process_due()
        self.assertEqual(self.prov.posts, 0)
        self.assertFalse(self.led.approve(r["refund_id"], "karim")["changed"])   # cannot undo
        self.assertEqual(self.led.get(r["refund_id"])["state"], L.REJECTED)

    def test_rejected_refund_allows_a_fresh_request_with_a_new_key(self):
        r = self.led.request(order(), PHONE, 6800)
        self.led.reject(r["refund_id"], "rahim")
        r2 = self.led.request(order(), PHONE, 6800)
        self.assertFalse(r2["duplicate"])
        self.assertNotEqual(r["idempotency_key"], r2["idempotency_key"])

    def test_two_approvers_at_once_exactly_one_wins_and_one_refund_is_sent(self):
        r = self.led.request(order(), PHONE, 6800)
        results = []
        ts = [threading.Thread(target=lambda n=n: results.append(self.led.approve(r["refund_id"], n)))
              for n in ("rahim", "karim", "salma", "nadia")]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sum(1 for x in results if x["changed"]), 1)
        self.run_until_done(r["refund_id"])
        self.assertEqual(len(self.prov.refunds_for("aurora", "ORD-2001")), 1)

    def test_approver_must_be_named(self):
        r = self.led.request(order(), PHONE, 6800)
        for bad in ("", "  ", None):
            with self.assertRaises(L.RefundRefused):
                self.led.approve(r["refund_id"], bad)


class ProviderFailures(Base):
    script = ["429", "500", "ok"]

    def test_429_and_500_are_retried_with_the_same_key_then_succeed(self):
        r = self.led.request(order(total=1000), PHONE, 1000)
        self.assertEqual(self.run_until_done(r["refund_id"])["state"], L.SUCCEEDED)
        self.assertEqual(self.prov.posts, 3)
        self.assertEqual(len(self.prov.refunds_for("aurora", "ORD-2001")), 1)


class SlowSuccess(Base):
    script = ["slow"]
    timeout = 0.25          # the client gives up while the provider is still "thinking"

    def test_timeout_after_money_moved_never_becomes_a_second_refund(self):
        r = self.led.request(order(total=1000), PHONE, 1000)
        first = self.led.process_due()
        self.assertEqual(first[0]["state"], L.APPROVED)            # unknown, not failed
        self.assertEqual(len(self.prov.refunds_for("aurora", "ORD-2001")), 1)   # money already moved
        self.assertEqual(self.run_until_done(r["refund_id"])["state"], L.SUCCEEDED)
        self.assertEqual(len(self.prov.refunds_for("aurora", "ORD-2001")), 1)
        self.assertEqual(self.prov.posts, 1)       # reconciled from the provider's list, never re-sent


class PermanentFailure(Base):
    script = ["400"]

    def test_provider_rejection_fails_without_retry_and_allows_a_new_request(self):
        r = self.led.request(order(total=1000), PHONE, 1000)
        self.assertEqual(self.run_until_done(r["refund_id"])["state"], L.FAILED)
        self.assertEqual(self.prov.posts, 1)
        self.assertEqual(self.led.request(order(total=1000), PHONE, 1000)["duplicate"], False)


class CrashSafety(Base):
    script = ["slow"]
    timeout = 5.0

    def test_crash_mid_refund_is_resumed_without_a_second_refund(self):
        r = self.led.request(order(total=1000), PHONE, 1000)
        claim = self.led._claim(r["refund_id"])                    # worker claims ...
        self.assertIsNotNone(claim)
        # ... sends the request (money moves at the provider) ...
        self.led.payments.refund("aurora", "ORD-2001", 1000, claim[1]["idempotency_key"])
        # ... and the process dies before the result is stored. State is stuck in `sending`.
        self.assertEqual(self.led.get(r["refund_id"])["state"], L.SENDING)
        self.now[0] += 120                                         # lease runs out; service restarts
        restarted = self.make()
        out = restarted.process_due()
        self.assertEqual(out[0]["state"], L.SUCCEEDED)
        self.assertEqual(len(self.prov.refunds_for("aurora", "ORD-2001")), 1)
        events = [(a["event"], a["to_state"]) for a in restarted.audit(r["refund_id"])]
        self.assertIn(("claimed", L.SENDING), events)

    def test_crash_before_the_request_is_sent_sends_it_exactly_once(self):
        r = self.led.request(order(total=1000), PHONE, 1000)
        self.assertIsNotNone(self.led._claim(r["refund_id"]))      # claimed, then dies. Nothing sent.
        self.now[0] += 120
        self.assertEqual(self.make().process_due()[0]["state"], L.SUCCEEDED)
        self.assertEqual(len(self.prov.refunds_for("aurora", "ORD-2001")), 1)

    def test_a_stale_worker_cannot_overwrite_the_new_owner(self):
        r = self.led.request(order(total=1000), PHONE, 1000)
        old_token, _ = self.led._claim(r["refund_id"])
        self.now[0] += 120
        self.led.process_due()                                     # a newer worker finishes it
        stale = self.led._finish(r["refund_id"], old_token, L.FAILED, "late", "stale-worker")
        self.assertTrue(stale["stale"])
        self.assertEqual(self.led.get(r["refund_id"])["state"], L.SUCCEEDED)

    def test_the_worker_does_not_double_send_when_two_run_at_once(self):
        r = self.led.request(order(total=1000), PHONE, 1000)
        ts = [threading.Thread(target=self.led.process_due) for _ in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(len(self.prov.refunds_for("aurora", "ORD-2001")), 1)


class Escalation(Base):
    script = ["500"] * 20

    def test_attempts_exhausted_goes_to_a_human_not_to_failed(self):
        self.led = self.make(max_attempts=3)
        r = self.led.request(order(total=1000), PHONE, 1000)
        done = self.run_until_done(r["refund_id"], rounds=30)
        self.assertEqual(done["state"], L.REVIEW)
        self.assertEqual(self.prov.posts, 3)
        self.assertEqual(len(self.led.for_order("aurora", "ORD-2001")), 1)   # still blocks a new one


class Reconcile(Base):
    def test_duplicate_at_provider_is_detected_and_escalated(self):
        r = self.led.request(order(total=1000), PHONE, 1000)
        self.run_until_done(r["refund_id"])
        self.prov.done.append({"tenant": "aurora", "order_id": "ORD-2001", "amount_bdt": 1000,
                               "refund_id": "extra"})              # something else refunded it too
        problems = self.led.reconcile_all()
        self.assertEqual(problems[0]["problem"], "duplicate_at_provider")

    def test_clean_state_reports_nothing(self):
        r = self.led.request(order(total=1000), PHONE, 1000)
        self.run_until_done(r["refund_id"])
        self.assertEqual(self.led.reconcile_all(), [])


class Audit(Base):
    def test_every_step_is_recorded_with_who_and_when(self):
        r = self.led.request(order(), PHONE, 6800, requested_by=f"customer:{PHONE}", policy_version="aurora@2026-11-15")
        self.led.approve(r["refund_id"], "rahim")
        self.run_until_done(r["refund_id"])
        trail = self.led.audit(r["refund_id"])
        steps = [(a["actor"], a["event"], a["to_state"]) for a in trail]
        self.assertEqual(steps[0], (f"customer:{PHONE}", "requested", None))
        self.assertIn(("approver:rahim", "approved", L.APPROVED), steps)
        self.assertEqual(steps[-1], ("worker", "outcome", L.SUCCEEDED))
        self.assertTrue(all(a["at"] for a in trail))
        self.assertEqual(self.led.get(r["refund_id"])["policy_version"], "aurora@2026-11-15")


if __name__ == "__main__":
    unittest.main()
