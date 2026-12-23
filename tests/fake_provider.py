"""A scriptable copy of the client's payment provider contract, for tests.

Same rules as mock_payments.py: 429 and 500 happen BEFORE anything is recorded, a
repeated Idempotency-Key returns the stored refund (409 if the body differs), and a
'slow' outcome records the refund, then waits, then answers (money has moved but the
caller may have given up). The script makes each outcome deterministic.
"""
import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


class FakeProvider:
    def __init__(self, script=None, slow_seconds=0.6):
        self.script = list(script or [])      # consumed per POST. Empty means "ok".
        self.slow_seconds = slow_seconds
        self.done, self.keys, self.posts = [], {}, 0
        self.lock = threading.Lock()
        fp = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body):
                data = json.dumps(body).encode()
                try:
                    self.send_response(code)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_GET(self):
                u = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                with fp.lock:
                    rows = [r for r in fp.done if all(r.get(k) == v for k, v in q.items())]
                self._send(200, {"refunds": rows})

            def do_POST(self):
                b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                rec = {"tenant": b["tenant"], "order_id": b["order_id"], "amount_bdt": int(b["amount_bdt"])}
                with fp.lock:
                    fp.posts += 1
                    step = fp.script.pop(0) if fp.script else "ok"
                if step == "429":
                    return self._send(429, {"error": "slow down"})
                if step == "500":
                    return self._send(500, {"error": "failed, nothing refunded"})
                if step == "400":
                    return self._send(400, {"error": "bad request"})
                key = self.headers.get("Idempotency-Key")
                with fp.lock:
                    if key and key in fp.keys:
                        old = fp.keys[key]
                        if any(old[k] != rec[k] for k in rec):
                            return self._send(409, {"error": "key reused with different body"})
                        return self._send(200, old)
                    rec["refund_id"] = uuid.uuid4().hex
                    fp.done.append(rec)
                    if key:
                        fp.keys[key] = rec
                if step == "slow":
                    time.sleep(fp.slow_seconds)
                self._send(200, rec)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def refunds_for(self, tenant, order_id):
        with self.lock:
            return [r for r in self.done if r["tenant"] == tenant and r["order_id"] == order_id]

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
