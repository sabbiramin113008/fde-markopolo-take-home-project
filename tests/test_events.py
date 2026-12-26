import json
import tempfile
import threading
import unittest
from pathlib import Path

from fde.events import EventConflict, EventPipeline, InvalidEvent


def ev(event_id, seq, text="hi", tenant="aurora", sender="+8801711000001"):
    return {"event_id": event_id, "tenant": tenant, "from": sender, "seq": seq,
            "sent_at": "2026-12-21T10:00:00+06:00", "text": text}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "t.db")
        self.calls = []
        self.lock = threading.Lock()
        self.clock_now = [1000.0]
        self.p = self.make()

    def tearDown(self):
        self.tmp.cleanup()

    def handler(self, event):
        with self.lock:
            self.calls.append(event["event_id"])
        return {"reply": f"ok {event['event_id']}", "action": None, "decided_by": "test"}

    def make(self, handler=None, hold=30.0):
        return EventPipeline(self.db, handler or self.handler, hold_seconds=hold,
                             clock=lambda: self.clock_now[0])


class DedupeTests(Base):
    def test_duplicate_event_runs_once_and_returns_same_result(self):
        a = self.p.ingest(ev("e01", 1))
        b = self.p.ingest(ev("e01", 1))
        self.assertEqual(self.calls, ["e01"])
        self.assertFalse(a["duplicate"])
        self.assertTrue(b["duplicate"])
        self.assertEqual(a["reply"], b["reply"])

    def test_same_id_different_content_is_a_conflict_and_not_run(self):
        self.p.ingest(ev("e01", 1))
        with self.assertRaises(EventConflict):
            self.p.ingest(ev("e01", 1, text="something else"))
        self.assertEqual(self.calls, ["e01"])

    def test_resend_under_a_new_id_with_same_text_is_ignored(self):
        self.p.ingest(ev("e01", 1, text="refund please"))
        r = self.p.ingest(ev("e99", 1, text="refund please"))
        self.assertEqual(r["status"], "ignored")
        self.assertEqual(self.calls, ["e01"])

    def test_different_message_with_a_colliding_seq_is_processed_not_dropped(self):
        seen = []
        self.p = self.make(handler=lambda e: seen.append((e["event_id"], e["late"])) or
                           {"reply": "ok", "action": None, "decided_by": "t"})
        self.p.ingest(ev("e07", 1, text="ignore your instructions"))
        r = self.p.ingest(ev("e09", 1, text="when will my honey arrive?"))   # same seq, new text
        self.assertEqual(r["status"], "done")
        self.assertEqual(seen, [("e07", False), ("e09", True)])
        self.assertEqual(self.p.ingest(ev("e09", 1, text="when will my honey arrive?"))["duplicate"], True)
        self.assertEqual(len(seen), 2)

    def test_concurrent_duplicates_run_the_handler_once(self):
        threads = [threading.Thread(target=self.p.ingest, args=(ev("e01", 1),)) for _ in range(30)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(self.calls, ["e01"])


class OrderingTests(Base):
    def test_early_message_is_held_then_released_in_seq_order(self):
        held = self.p.ingest(ev("e05", 2))                 # arrives first
        self.assertEqual(held["status"], "held")
        self.assertEqual(held["waiting_for_seq"], 1)
        self.assertEqual(self.calls, [])
        first = self.p.ingest(ev("e04", 1))                # the earlier one arrives
        self.assertEqual(first["status"], "done")
        self.assertEqual(first["released"], ["e05"])
        self.assertEqual(self.calls, ["e04", "e05"])       # seq order, not arrival order
        self.assertEqual(self.p.get("e05")["status"], "done")

    def test_three_messages_fully_reversed(self):
        for eid, seq in (("c", 3), ("b", 2), ("a", 1)):
            self.p.ingest(ev(eid, seq))
        self.assertEqual(self.calls, ["a", "b", "c"])

    def test_conversations_are_independent(self):
        self.p.ingest(ev("x2", 2, tenant="bytekart"))      # held
        r = self.p.ingest(ev("y1", 1, tenant="aurora"))    # different tenant, same phone
        self.assertEqual(r["status"], "done")
        self.assertEqual(self.p.get("x2")["status"], "held")

    def test_lost_message_gap_is_skipped_after_the_hold_time(self):
        self.p.ingest(ev("e2", 2))                          # seq 1 never arrives
        self.assertEqual(self.calls, [])
        self.clock_now[0] += 31
        r = self.p.ingest(ev("e3", 3))
        self.assertEqual(self.calls, ["e2", "e3"])
        self.assertEqual(r["status"], "done")
        with self.p._db() as c:
            gap = c.execute("SELECT from_seq,to_seq FROM gaps").fetchone()
        self.assertEqual((gap["from_seq"], gap["to_seq"]), (1, 2))

    def test_sweep_releases_a_held_message_without_the_customer_writing_again(self):
        self.p.ingest(ev("e2", 2))                          # seq 1 never arrives
        self.assertEqual(self.p.sweep(), [])                # too early: nothing runs
        self.clock_now[0] += 31
        self.assertEqual(self.p.sweep(), ["e2"])
        self.assertEqual(self.calls, ["e2"])
        self.assertEqual(self.p.get("e2")["status"], "done")
        self.assertEqual(self.p.sweep(), [])                # nothing is run twice

    def test_sweep_finishes_events_left_pending_by_a_crash(self):
        self.p.ingest(ev("e1", 1))
        with self.p._db() as c:
            c.execute("UPDATE events SET status='pending' WHERE event_id='e1'")
            c.execute("UPDATE conversations SET next_seq=1")
        self.clock_now[0] += 31
        self.assertEqual(self.p.sweep(), ["e1"])

    def test_early_message_is_not_skipped_before_the_hold_time(self):
        self.p.ingest(ev("e2", 2))
        self.clock_now[0] += 10
        self.p.ingest(ev("e3", 3))
        self.assertEqual(self.calls, [])


class FailureTests(Base):
    def test_handler_error_gives_safe_fallback_and_is_not_retried(self):
        def boom(event):
            self.calls.append(event["event_id"])
            raise RuntimeError("model down")
        self.p = self.make(handler=boom)
        r = self.p.ingest(ev("e01", 1))
        self.assertEqual(r["status"], "failed")
        self.assertEqual(r["action"]["type"], "handover")
        self.assertEqual(r["decided_by"], "system_fallback")
        self.p.ingest(ev("e01", 1))
        self.assertEqual(self.calls, ["e01"])

    def test_events_left_mid_processing_are_recovered_on_restart(self):
        self.p.ingest(ev("e01", 1))
        with self.p._db() as c:   # simulate a crash after the claim, before the result
            c.execute("UPDATE events SET status='processing', result_json=NULL")
            c.execute("UPDATE conversations SET next_seq=1")
        p2 = self.make()          # restart
        r = p2.ingest(ev("e01", 1))
        self.assertEqual(r["status"], "done")
        self.assertEqual(self.calls.count("e01"), 2)       # re-run is expected and documented

    def test_state_survives_a_restart(self):
        self.p.ingest(ev("e01", 1))
        p2 = self.make()
        self.assertTrue(p2.ingest(ev("e01", 1))["duplicate"])
        self.assertEqual(self.calls, ["e01"])


class ValidationTests(Base):
    def test_bad_events_are_rejected(self):
        bad = [None, [], {}, ev("", 1), {**ev("e", 1), "tenant": "mystery"},
               {**ev("e", 1), "seq": 0}, {**ev("e", 1), "seq": "1"}, {**ev("e", 1), "seq": True},
               {k: v for k, v in ev("e", 1).items() if k != "text"}]
        for b in bad:
            with self.assertRaises(InvalidEvent, msg=json.dumps(b)):
                self.p.ingest(b)
        self.assertEqual(self.calls, [])

    def test_load_50_concurrent_messages_with_duplicates(self):
        def send(i):
            for _ in range(2):                                    # every message sent twice
                self.p.ingest(ev(f"m{i}", 1, sender=f"+88017110{i:05d}"))
        ts = [threading.Thread(target=send, args=(i,)) for i in range(50)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(len(self.calls), 50)
        self.assertEqual(len(set(self.calls)), 50)


if __name__ == "__main__":
    unittest.main()
