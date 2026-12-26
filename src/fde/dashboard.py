"""Operations dashboard: cost, latency, failures and pending approvals per brand, with alerts.

  GET /dashboard/data   JSON for the approver's brands (same key and brand scoping as /approvals)
  GET /dashboard        a page that reads the JSON and shows one card per brand

Alerts are plain threshold rules over the stored decisions and the refund ledger, so
they are cheap to read and easy to explain. Each alert has a level, a code and a sentence.
"""
from __future__ import annotations

import base64
import hashlib
import os

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from fde.approvals import _approver

MIN_SAMPLE = 10      # rates need at least this many messages before they can raise an alert


def limits() -> dict:
    return {"cost_per_message": float(os.environ.get("FDE_MAX_AVG_COST_USD", "0.005")),
            "latency_p95_ms": int(os.environ.get("FDE_ALERT_P95_MS", "5000")),
            "degraded_rate": float(os.environ.get("FDE_ALERT_DEGRADED_RATE", "0.10")),
            "pending_age_seconds": int(os.environ.get("FDE_ALERT_PENDING_SECONDS", str(4 * 3600)))}


def alerts_for(m: dict, lim: dict) -> list[dict]:
    """m is one brand's metrics merged with its refund summary."""
    out = []

    def add(level, code, text):
        out.append({"level": level, "code": code, "text": text})

    cost, cap = m["cost_usd_per_message"], lim["cost_per_message"]
    if cost > cap:
        add("critical", "cost_over_limit", f"Average cost USD {cost:.5f} per message is over the USD {cap} limit.")
    elif cost > 0.8 * cap:
        add("warning", "cost_near_limit", f"Average cost USD {cost:.5f} per message is above 80% of the USD {cap} limit.")
    if m["messages"] >= MIN_SAMPLE:
        if m["latency_ms_p95"] and m["latency_ms_p95"] > lim["latency_p95_ms"]:
            add("warning", "slow", f"Slowest 5% of replies take over {m['latency_ms_p95']} ms (limit {lim['latency_p95_ms']} ms).")
        rate = m["degraded"] / m["messages"]
        if rate > lim["degraded_rate"]:
            add("warning", "model_degraded", f"{rate:.0%} of replies ran without the model (limit {lim['degraded_rate']:.0%}).")
    if m["failed"]:
        add("critical", "refund_failed", f"{m['failed']} refund(s) failed or need a person to check the payment.")
    if m.get("reconcile_problems"):
        add("critical", "reconcile_mismatch",
            f"The ledger and the payment provider disagree on {m['reconcile_problems']} refund(s). Check the audit trail.")
    if m["pending_approvals"] and m["oldest_pending_seconds"] > lim["pending_age_seconds"]:
        hours = m["oldest_pending_seconds"] // 3600
        add("warning", "approval_waiting", f"A refund has waited {hours} h for approval.")
    return out


def build_dashboard_router() -> APIRouter:
    r = APIRouter()

    @r.get("/dashboard/data")
    def data(request: Request):
        who = _approver(request)
        st = request.app.state
        lim = limits()
        brands = sorted(who.brands)
        per = st.store.brand_metrics(brands)
        rows = {}
        for b in brands:
            m = {**per[b], **st.ledger.brand_summary(b), "reconcile_problems": st.ledger.reconcile_problems(b)}
            m["alerts"] = alerts_for(m, lim)
            rows[b] = m
        return {"approver": who.name, "limits": lim, "brands": rows,
                "alert_count": sum(len(v["alerts"]) for v in rows.values())}

    @r.get("/dashboard", response_class=HTMLResponse)
    def page():
        return HTMLResponse(PAGE, headers={
            "Content-Security-Policy": ("default-src 'none'; connect-src 'self'; "
                                        f"script-src 'sha256-{_HASH}'; style-src 'unsafe-inline'; "
                                        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"),
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    return r


SCRIPT = r"""
const $ = (id) => document.getElementById(id);
function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }
function stat(label, value, bad) { const d = el("div", "stat" + (bad ? " bad" : "")); d.appendChild(el("div", "v", value)); d.appendChild(el("div", "l", label)); return d; }
const ms = (v) => v == null ? "n/a" : v + " ms";
async function load() {
  const res = await fetch("/dashboard/data", {headers: {"X-Approver-Key": $("key").value.trim()}});
  const box = $("cards"); box.textContent = "";
  if (!res.ok) { $("msg").textContent = res.status === 401 ? "Wrong key." : "Error " + res.status; return; }
  const d = await res.json();
  $("msg").textContent = d.alert_count ? d.alert_count + " alert(s) open." : "No alerts.";
  for (const [brand, m] of Object.entries(d.brands)) {
    const c = el("section", "card"); c.appendChild(el("h2", "", brand));
    const g = el("div", "grid");
    g.appendChild(stat("messages", String(m.messages)));
    g.appendChild(stat("cost per message", "USD " + m.cost_usd_per_message.toFixed(5), m.cost_usd_per_message > d.limits.cost_per_message));
    g.appendChild(stat("latency p50 / p95", ms(m.latency_ms_p50) + " / " + ms(m.latency_ms_p95), m.latency_ms_p95 > d.limits.latency_p95_ms));
    g.appendChild(stat("ran without the model", String(m.degraded), false));
    g.appendChild(stat("refund failures", String(m.failed), m.failed > 0));
    g.appendChild(stat("pending approvals", String(m.pending_approvals), false));
    g.appendChild(stat("open handovers", String(m.open_cases), false));
    c.appendChild(g);
    if (!m.alerts.length) c.appendChild(el("p", "ok", "No alerts."));
    for (const a of m.alerts) c.appendChild(el("p", "alert " + a.level, a.text));
    box.appendChild(c);
  }
}
$("load").addEventListener("click", load);
"""
_HASH = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()

PAGE = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Operations dashboard</title>
<style>
body{{font:15px system-ui,sans-serif;margin:2rem auto;max-width:64rem;padding:0 1rem;color:#1a1a1a}}
input{{padding:.5rem;width:20rem;font-size:16px}} button{{padding:.5rem 1rem;border:1px solid #888;border-radius:6px;background:#fff;cursor:pointer;font-size:16px}}
#msg{{margin:.8rem 0;color:#444}} .card{{border:1px solid #ddd;border-radius:12px;padding:1rem 1.2rem;margin:1rem 0}}
h2{{margin:0 0 .8rem;text-transform:capitalize}} .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(10rem,1fr));gap:.8rem}}
.stat .v{{font-size:1.15rem;font-weight:600}} .stat .l{{color:#666;font-size:.85rem}} .stat.bad .v{{color:#b42318}}
.alert{{margin:.6rem 0 0;padding:.5rem .7rem;border-radius:8px}} .critical{{background:#fde8e6;color:#7a1710}} .warning{{background:#fff4d6;color:#6b4a00}}
.ok{{margin:.6rem 0 0;color:#1a7f37}}
</style></head><body>
<h1>Operations dashboard</h1>
<p>Cost, speed, failures and waiting approvals for each brand you can see.</p>
<input id="key" type="password" placeholder="Your approver key" autocomplete="off">
<button id="load">Load dashboard</button>
<div id="msg"></div>
<div id="cards"></div>
<script>{SCRIPT}</script>
</body></html>"""
