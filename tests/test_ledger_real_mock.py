"""Soak test against the client's real mock_payments.py (random 429, 500 and 12 s slow successes).

Skipped when the file is not present. Point FDE_MOCK_PAYMENTS at it to run.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fde import ledger as L
from fde.cleaning import Order
from fde.payments import PaymentClient

MOCK = Path(os.environ.get("FDE_MOCK_PAYMENTS", "shared-by-hr/fde-data-pack/mock_payments.py"))
N = int(os.environ.get("FDE_SOAK_N", "40"))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless(MOCK.exists(), "mock_payments.py not found (set FDE_MOCK_PAYMENTS)")
class RealMockSoak(unittest.TestCase):
    def test_n_refunds_at_once_each_paid_exactly_once(self):
        port = free_port()
        proc = subprocess.Popen([sys.executable, str(MOCK)], env={**os.environ, "PORT": str(port)},
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            base = f"http://127.0.0.1:{port}"
            for _ in range(50):
                try:
                    urllib.request.urlopen(base + "/refunds", timeout=1).read()
                    break
                except Exception:
                    time.sleep(0.1)
            with tempfile.TemporaryDirectory() as d:
                led = L.RefundLedger(str(Path(d) / "l.db"), PaymentClient(base, timeout=2.0),
                                     backoff=lambda n: 0.05, max_attempts=40)
                ids = {}
                for i in range(N):
                    o = Order(tenant="aurora", order_id=f"ORD-{3000 + i}", phone="+8801711000001",
                              item="x", qty=1, total_bdt=1900, order_date=None, status="delivered",
                              payment="card")
                    ids[led.request(o, "+8801711000001", 1000 + i)["refund_id"]] = o.order_id

                deadline = time.time() + 150
                with ThreadPoolExecutor(max_workers=12) as ex:
                    while time.time() < deadline:
                        pending = [r for r in ids if led.get(r)["state"] not in (L.SUCCEEDED, L.REVIEW, L.FAILED)]
                        if not pending:
                            break
                        list(ex.map(led.process_one, pending))
                        time.sleep(0.1)

                states = {r: led.get(r)["state"] for r in ids}
                self.assertEqual(set(states.values()), {L.SUCCEEDED}, states)
                held = json.loads(urllib.request.urlopen(base + "/refunds?tenant=aurora").read())["refunds"]
                per_order = {}
                for r in held:
                    per_order[r["order_id"]] = per_order.get(r["order_id"], 0) + 1
                self.assertEqual(len(per_order), N)
                self.assertTrue(all(c == 1 for c in per_order.values()), per_order)   # never twice
                self.assertEqual(led.reconcile_all(), [])
        finally:
            proc.kill()


if __name__ == "__main__":
    unittest.main()
