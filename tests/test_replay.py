import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HEADER = ["order_id", "tenant", "phone", "item", "qty", "total_bdt", "order_date", "status", "payment"]


class ReplayScriptTests(unittest.TestCase):
    def test_replays_events_in_order_and_shows_duplicates_and_held_messages(self):
        try:
            import fastapi  # noqa: F401
        except ImportError:
            self.skipTest("fastapi not installed")
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            with open(d / "o.csv", "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(HEADER)
                w.writerow(["ORD-2001", "bytekart", "01711000003", "27-inch monitor", "1", "24500", "2026-12-15", "shipped", "card"])
            base = {"tenant": "bytekart", "from": "+8801711000003", "sent_at": "2026-12-21T10:05:00+06:00"}
            events = [
                {**base, "event_id": "a2", "seq": 2, "text": "actually don't cancel, just change the address to House 7"},
                {**base, "event_id": "a1", "seq": 1, "text": "cancel my monitor order ORD-2001"},
                {**base, "event_id": "a1", "seq": 1, "text": "cancel my monitor order ORD-2001"},
            ]
            (d / "e.jsonl").write_text("\n".join(json.dumps(e) for e in events))
            r = subprocess.run([sys.executable, "-W", "ignore", str(ROOT / "eval/replay_samples.py"), str(d / "e.jsonl"),
                                str(d / "o.csv"), "--out", str(d / "r.md")], capture_output=True, text=True, env={"PATH": "", "PYTHONPATH": str(ROOT / "src")})
            self.assertEqual(r.returncode, 0, r.stderr)
            md = (d / "r.md").read_text()
            self.assertIn("| 1 | a2 |", md)
            self.assertIn("202", md)                          # a2 was held
            self.assertIn("a1 (duplicate)", md)
            self.assertIn("a2 was held", md)
            self.assertIn("cancel_too_late_shipped", md)


if __name__ == "__main__":
    unittest.main()
