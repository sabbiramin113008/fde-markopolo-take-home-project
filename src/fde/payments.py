"""Client for the payment provider (mock_payments.py contract).

POST /refund {tenant, order_id, amount_bdt} + Idempotency-Key  -> 200 | 400 | 409 | 429 | 500
GET  /refunds?tenant=..&order_id=..                           -> {"refunds": [...]}

The only thing this module decides is what an outcome MEANS for money:

  OK         the provider confirmed the refund (200).
  RETRY      we do not know that money did NOT move (timeout, dropped connection,
             429, 5xx). Safe to retry ONLY because every call carries the same
             Idempotency-Key. Never treat this as a failure.
  PERMANENT  the provider rejected the request itself (400, other 4xx). Retrying
             the same request cannot help.
  CONFLICT   409: the key was reused with a different body. That is our bug.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

OK, RETRY, PERMANENT, CONFLICT = "ok", "retry", "permanent", "conflict"


@dataclass
class PayResult:
    outcome: str
    detail: str = ""
    provider_refund_id: str | None = None


class PaymentUnavailable(Exception):
    """The provider could not be asked (used by the list call)."""


class PaymentClient:
    def __init__(self, base_url: str, timeout: float = 15.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout   # above the provider's slow path, but a timeout is still "unknown"

    def refund(self, tenant: str, order_id: str, amount_bdt: int, idempotency_key: str) -> PayResult:
        body = json.dumps({"tenant": tenant, "order_id": order_id, "amount_bdt": int(amount_bdt)}).encode()
        req = urllib.request.Request(self.base_url + "/refund", body, method="POST", headers={
            "Content-Type": "application/json", "Idempotency-Key": idempotency_key})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.loads(r.read())
                return PayResult(OK, "200", data.get("refund_id"))
        except urllib.error.HTTPError as e:
            code = e.code
            if code == 409:
                return PayResult(CONFLICT, "409 key reused with different body")
            if code == 429 or code >= 500:
                return PayResult(RETRY, str(code))
            return PayResult(PERMANENT, str(code))
        except Exception as e:  # noqa: BLE001  timeout, reset, DNS: outcome unknown
            return PayResult(RETRY, f"unknown:{type(e).__name__}")

    def list_refunds(self, tenant: str, order_id: str) -> list[dict]:
        q = urllib.parse.urlencode({"tenant": tenant, "order_id": order_id})
        try:
            with urllib.request.urlopen(f"{self.base_url}/refunds?{q}", timeout=self.timeout) as r:
                return json.loads(r.read())["refunds"]
        except Exception as e:  # noqa: BLE001
            raise PaymentUnavailable(type(e).__name__) from e
