import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class EvalGate(unittest.TestCase):
    def test_the_evaluation_passes_in_rules_mode(self):
        with tempfile.TemporaryDirectory() as out:
            r = subprocess.run([sys.executable, "-W", "ignore", str(ROOT / "eval" / "run_eval.py"), "--out", out],
                               capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout[-2000:])
            self.assertTrue((Path(out) / "report.md").exists())


if __name__ == "__main__":
    unittest.main()
