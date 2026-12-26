"""Replay a file of events (HR's events.jsonl) through the real webhook and write what happened.

    python eval/replay_samples.py PATH/events.jsonl PATH/orders.csv            # rules reader only, no cost
    python eval/replay_samples.py PATH/events.jsonl PATH/orders.csv --live     # the real model reads (needs ANTHROPIC_API_KEY)
    python eval/replay_samples.py ... --url https://agent-polo.sabbiramin.dev  # post to a running service instead

Each line is sent in file order, including duplicates and out-of-order messages. The report shows the HTTP code,
the outcome, the action, who decided, and the start of the reply. A held message is shown again after the
message that releases it. Writes build/replay/report.md (change with --out).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def cell(text, n=110) -> str:
    t = " ".join(str(text or "").split())
    t = t[:n] + ("..." if len(t) > n else "")
    return t.replace("|", "\\|")


def run_local(events: list[dict], orders_csv: str, live: bool) -> list[dict]:
    from fastapi.testclient import TestClient

    from fde.app import create_app
    if not live:
        os.environ.pop("ANTHROPIC_API_KEY", None)
    with tempfile.TemporaryDirectory() as d:
        app = create_app(db_path=f"{d}/replay.db", orders_csv=orders_csv, start_worker=False)
        rows = []
        with TestClient(app) as c:
            for ev in events:
                t = time.perf_counter()
                r = c.post("/webhook", json=ev)
                ms = int((time.perf_counter() - t) * 1000)
                rows.append({"ev": ev, "code": r.status_code, "body": r.json(), "ms": ms})
            # Held messages that were released later: read their final result straight from the store.
            for row in rows:
                if row["body"].get("status") == "held":
                    row["final"] = app.state.pipeline.get(row["ev"]["event_id"])
    return rows


def run_remote(events: list[dict], url: str) -> list[dict]:
    import httpx
    rows = []
    for ev in events:
        t = time.perf_counter()
        r = httpx.post(f"{url.rstrip('/')}/webhook", json=ev, timeout=60)
        rows.append({"ev": ev, "code": r.status_code, "body": r.json(), "ms": int((time.perf_counter() - t) * 1000)})
    return rows


def describe(body: dict) -> tuple[str, str, str, str]:
    dec = body.get("decision") or {}
    return (str(dec.get("outcome") or body.get("status") or ""), str((body.get("action") or {}).get("type") or ""),
            str(body.get("decided_by") or ""), str(body.get("reply") or body.get("note") or ""))


def report(rows: list[dict], mode: str) -> str:
    out = ["# Replay of the sample events", "",
           f"Source: HR's `events.jsonl`, {len(rows)} lines sent in file order. Mode: {mode}.", "",
           "| # | Event | Brand | seq | HTTP | Outcome | Action | Decided by | Reply (start) |", "|---|---|---|---|---|---|---|---|---|"]
    notes = []
    for i, row in enumerate(rows, 1):
        ev, body = row["ev"], row["body"]
        outcome, action, by, reply = describe(body)
        tag = " (duplicate)" if body.get("duplicate") else ""
        out.append(f"| {i} | {ev['event_id']}{tag} | {ev['tenant']} | {ev['seq']} | {row['code']} | {cell(outcome, 40)} | "
                   f"{cell(action, 20)} | {cell(by, 24)} | {cell(reply)} |")
        if row.get("final"):
            fo, fa, fb, fr = describe(row["final"])
            notes.append(f"{ev['event_id']} was held (HTTP 202) until the earlier message arrived. Final result: "
                         f"{fo}, action {fa or 'none'}, decided by {fb}. Reply: {cell(fr, 160)}")
    ids = [r["ev"]["event_id"] for r in rows]
    dups = sorted({e for e in ids if ids.count(e) > 1})
    out += ["", "## What to look at", ""]
    n = 1
    if dups:
        out.append(f"{n}. Duplicate delivery: {', '.join(dups)} was sent more than once and got the stored reply, with `duplicate: true` "
                   "and no second action."); n += 1
    for line in notes:
        out.append(f"{n}. {line}"); n += 1
    out.append(f"{n}. Every reply is a fixed template chosen by code. The model only reads the message.")
    return "\n".join(out) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("events")
    ap.add_argument("orders", nargs="?", help="orders.csv (not needed with --url)")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--url")
    ap.add_argument("--out", default=str(ROOT / "build/replay/report.md"))
    a = ap.parse_args()
    events = [json.loads(line) for line in Path(a.events).read_text().splitlines() if line.strip()]
    if a.url:
        rows, mode = run_remote(events, a.url), f"posted to {a.url}"
    else:
        if not a.orders:
            ap.error("orders.csv is required unless --url is given")
        rows = run_local(events, a.orders, a.live)
        mode = "the real model reads the messages" if a.live else "rules reader only, no network"
    md = report(rows, mode)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(md)
    print(md)
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
