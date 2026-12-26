"""Kill the real service in the middle of refunds, restart it, and audit the payment provider.

    FDE_MOCK_PAYMENTS=path/to/mock_payments.py .venv/bin/python loadtest/crash_test.py [--refunds 8] [--kills 2]

The brief says: "We will kill your service in the middle of a refund and restart it. It must finish or report
every pending action correctly." This does that with SIGKILL, no warning, no clean shutdown:

  1. Start HR's flaky mock (10% 429, 15% 500, 20% answer after 12 s) and the service on a fresh database.
  2. Create N refunds above BDT 2,000 (a damage claim, then a photo) and approve them all.
  3. Watch the ledger. As soon as a refund is in `sending`, kill -9 the service. Do it --kills times.
  4. Restart the service on the same database each time.
  5. Wait for every refund to reach a final state.
  6. Audit the provider: one refund per order, right amount, nothing unapproved, and report any refund the
     service had to resume after a crash.

The recovery lease is shortened to 8 s here (FDE_LEASE_SECONDS) so the test is quick. The default is 60 s, so in
production a refund that was mid-send when the process died is picked up between 60 s and about 62 s after restart.

Writes build/crash/report.md and report.json. Exit code 1 if any check fails.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_load import HEADER, KEY_A, MOCK, ROOT, free_port, wait_up  # noqa: E402

import csv  # noqa: E402

FINAL = ("succeeded", "failed", "needs_review", "rejected")


def build_orders(path: Path, n: int):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        for i in range(n):
            w.writerow([f"ORD-{3000 + i}", "aurora", f"0171{i:07d}", "Jamdani saree", 1 + i % 3, 2500 * (1 + i % 3), "2026-12-10", "delivered", "bKash"])   # one unit price, or the cleaner locks the order


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refunds", type=int, default=8)
    ap.add_argument("--kills", type=int, default=2)
    ap.add_argument("--wait", type=int, default=240)
    ap.add_argument("--out", default=str(ROOT / "build" / "crash"))
    a = ap.parse_args()
    if not MOCK.exists():
        print(f"payment mock not found at {MOCK}. Set FDE_MOCK_PAYMENTS=path/to/mock_payments.py")
        return 2
    n = a.refunds
    tmp = tempfile.TemporaryDirectory()
    d = Path(tmp.name)
    build_orders(d / "orders.csv", n)
    mp, sp = free_port(), free_port()
    base = f"http://127.0.0.1:{sp}"
    hdr = {"X-Approver-Key": KEY_A}
    procs: list[subprocess.Popen] = []
    checks: list[tuple[str, bool, str]] = []
    log: list[str] = []

    def check(name, ok, detail=""):
        checks.append((name, bool(ok), detail))
        print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))

    env = {**os.environ, "FDE_ORDERS_CSV": str(d / "orders.csv"), "FDE_DB": str(d / "crash.db"), "FDE_DEMO": "0",
           "FDE_PAYMENTS_URL": f"http://127.0.0.1:{mp}", "FDE_WORKER": "1", "FDE_LEASE_SECONDS": "8",
           "FDE_APPROVER_KEYS": f"rahim:{KEY_A}", "PYTHONPATH": str(ROOT / "src"), "ANTHROPIC_API_KEY": ""}

    def start_service() -> subprocess.Popen:
        p = subprocess.Popen([sys.executable, "-m", "uvicorn", "fde.app:create_app", "--factory", "--port", str(sp),
                              "--log-level", "warning"], env=env, cwd=ROOT)
        procs.append(p)
        wait_up(f"{base}/health")
        return p

    def states(ids):
        out = {}
        for rid in ids:
            try:
                out[rid] = httpx.get(f"{base}/approvals/{rid}", headers=hdr, timeout=5).json().get("state")
            except Exception:  # noqa: BLE001  service is down or restarting
                out[rid] = None
        return out

    try:
        procs.append(subprocess.Popen([sys.executable, str(MOCK)], env={**os.environ, "PORT": str(mp)},
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        wait_up(f"http://127.0.0.1:{mp}/refunds")
        svc = start_service()

        # 2. create and approve the refunds
        def ev(eid, phone, seq, text, **kw):
            return {"event_id": eid, "tenant": "aurora", "from": phone, "seq": seq,
                    "sent_at": "2026-12-22T10:00:00+06:00", "text": text, **kw}
        for i in range(n):
            ph = "+88" + f"0171{i:07d}"
            r = httpx.post(f"{base}/webhook", json=ev(f"c{i}", ph, 1, f"saree te chhera ache, taka ferot chai ORD-{3000 + i}"), timeout=30)
            assert r.json()["decision"]["outcome"] == "refund_need_photo", r.text
            httpx.post(f"{base}/webhook", json=ev(f"p{i}", ph, 2, "", attachments=[{"type": "image", "url": "https://example.test/p.jpg"}]), timeout=30)
        pend = httpx.get(f"{base}/approvals", headers=hdr, timeout=30).json()["pending"]
        check(f"{n} refunds above BDT 2,000 are waiting for approval", len(pend) == n, f"pending={len(pend)}")
        ids = [p["refund_id"] for p in pend]
        amounts = {p["order_id"]: p["amount_bdt"] for p in pend}
        for rid in ids:
            httpx.post(f"{base}/approvals/{rid}/approve", headers=hdr, timeout=30)

        # 3 and 4. kill while a refund is being sent, restart, repeat
        killed_while_sending = 0
        for k in range(a.kills):
            deadline = time.time() + 60
            caught = False
            while time.time() < deadline:
                st = states(ids)
                if "sending" in st.values():
                    caught = True
                    break
                if all(s in FINAL for s in st.values() if s):
                    break
                time.sleep(0.05)
            svc.send_signal(signal.SIGKILL)
            svc.wait()
            killed_while_sending += caught
            log.append(f"kill {k + 1}: SIGKILL, a refund was in 'sending': {caught}")
            print(log[-1])
            time.sleep(0.5)
            svc = start_service()
        check(f"the service was killed {a.kills} times with SIGKILL", len(log) == a.kills)
        check("at least one kill landed while a refund was being sent", killed_while_sending >= 1, f"{killed_while_sending} of {a.kills}")

        # 5. wait for every refund to finish
        t0 = time.time()
        st = {}
        while time.time() - t0 < a.wait:
            st = states(ids)
            if all(s in FINAL for s in st.values()):
                break
            time.sleep(2)
        took = time.time() - t0
        tally = {s: list(st.values()).count(s) for s in sorted({str(v) for v in st.values()})}
        check("after the restarts every refund reached a final state", all(s in FINAL for s in st.values()), f"{tally} after {took:.0f}s")

        # 6. audit the provider
        rows = {p["order_id"]: httpx.get(f"http://127.0.0.1:{mp}/refunds", params={"tenant": "aurora", "order_id": p["order_id"]}).json()["refunds"]
                for p in pend}
        doubles = {k: len(v) for k, v in rows.items() if len(v) > 1}
        check("the provider holds at most one refund per order (no double payment)", not doubles, str(doubles))
        ok_ids = [p for p in pend if st.get(p["refund_id"]) == "succeeded"]
        check("every succeeded refund is at the provider exactly once with the right amount",
              all(len(rows[p["order_id"]]) == 1 and rows[p["order_id"]][0]["amount_bdt"] == amounts[p["order_id"]] for p in ok_ids),
              f"{len(ok_ids)} succeeded")
        reported = [p for p in pend if st.get(p["refund_id"]) in ("failed", "needs_review")]
        log.append(f"refunds reported as failed or needing review: {len(reported)}")
        moved = sum(r["amount_bdt"] for v in rows.values() for r in v)
        check("money at the provider equals the sum of succeeded refunds (plus any reported for review)",
              moved >= sum(amounts[p["order_id"]] for p in ok_ids) and
              moved <= sum(amounts[p["order_id"]] for p in ok_ids + reported), f"{moved}")

        resumed, claims = 0, {}
        for p in pend:
            trail = httpx.get(f"{base}/approvals/{p['refund_id']}", headers=hdr, timeout=30).json().get("audit", [])
            claims[p["order_id"]] = sum(1 for t in trail if t["event"] == "claimed")
            resumed += sum(1 for t in trail if t["event"] == "claimed" and (t.get("detail") or {}).get("resumed_after_crash"))
        check("the audit trail shows refunds resumed after a crash", resumed >= 1, f"{resumed} resumed")
        log.append(f"claims per refund after the kills: {sorted(claims.values())}")

        summary = {"refunds": n, "kills": a.kills, "kills_while_sending": killed_while_sending, "final_states": tally,
                   "seconds_to_final_state": round(took), "provider_total_bdt": moved, "resumed_after_crash": resumed,
                   "checks_passed": sum(c[1] for c in checks), "checks_total": len(checks)}
        o = Path(a.out)
        o.mkdir(parents=True, exist_ok=True)
        (o / "report.json").write_text(json.dumps({"summary": summary, "log": log,
                                                   "checks": [{"name": n_, "ok": ok, "detail": dt} for n_, ok, dt in checks]}, indent=2))
        lines = ["# Crash test report", "",
                 f"Real service and HR's real payment mock. {n} refunds above BDT 2,000 approved, then the service was killed with SIGKILL "
                 f"{a.kills} times while refunds were being sent ({killed_while_sending} of the kills caught a refund in `sending`) and restarted on the same database each time. "
                 "The recovery lease was set to 8 s for speed. The default is 60 s.", "",
                 f"1. Final states: {tally}, {took:.0f} s after the last restart.",
                 f"2. Money at the provider: BDT {moved}.",
                 f"3. Refunds resumed after a crash (audit trail): {resumed}.",
                 f"4. Checks passed: {summary['checks_passed']}/{summary['checks_total']}.", "", "| Check | Result |", "|---|---|"]
        lines += [f"| {n_} | {'pass' if ok else 'FAIL'}{' (' + dt + ')' if dt else ''} |" for n_, ok, dt in checks]
        (o / "report.md").write_text("\n".join(lines) + "\n")
        return 0 if all(c[1] for c in checks) else 1
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(5)
            except Exception:  # noqa: BLE001
                p.kill()
        tmp.cleanup()


if __name__ == "__main__":
    sys.exit(main())
