"""Placeholder handler. Real logic (language, intent, policy, actions) comes next.

It already uses the scoping rule: only this brand's orders for this sender's phone.
It never changes anything and never reveals order details.
"""
from __future__ import annotations

from fde.cleaning import CleanResult, normalise_phone


def make_handler(orders: CleanResult):
    def handle(event: dict) -> dict:
        phone = normalise_phone(event["from"])
        mine = orders.by_phone(event["tenant"], phone) if phone else []
        return {
            "reply": "Thanks, we have your message. A teammate will follow up shortly.",
            "action": None,
            "decided_by": "stub_handler",
            "matched_orders": len(mine),
        }
    return handle
