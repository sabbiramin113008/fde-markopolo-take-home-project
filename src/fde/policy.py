"""Brand policies as dated, versioned data. Edit a file and the next message uses it.

Each brand has a JSON file with a list of versions. A version has an `effective_from`
date and a `rules` object. The version used for a decision is the latest one whose
effective_from is on or before the date the customer SENT the message, so replaying an
old message gives the same answer, and a new policy with a future date changes nothing
until that day. Every decision records "brand@version".

Files are re-read when their modification time changes, so no redeploy is needed.
A malformed file keeps the last good copy in memory and logs the problem. It never
becomes an empty policy.
"""
from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from datetime import date
from pathlib import Path

log = logging.getLogger("fde.policy")


@dataclass(frozen=True)
class PolicyVersion:
    brand: str
    version: str
    effective_from: date
    rules: dict
    note: str = ""

    @property
    def label(self) -> str:
        return f"{self.brand}@{self.version}"


class PolicyStore:
    def __init__(self, directory: str | Path):
        self.dir = Path(directory)
        self._cache: dict[str, tuple[float, list[PolicyVersion]]] = {}
        self._lock = threading.Lock()

    def _load(self, brand: str) -> list[PolicyVersion]:
        path = self.dir / f"{brand}.json"
        mtime = path.stat().st_mtime
        with self._lock:
            hit = self._cache.get(brand)
            if hit and hit[0] == mtime:
                return hit[1]
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                versions = sorted(
                    (PolicyVersion(brand, v["version"], date.fromisoformat(v["effective_from"]),
                                   v["rules"], v.get("note", "")) for v in data["versions"]),
                    key=lambda v: v.effective_from)
                if not versions:
                    raise ValueError("no versions")
            except Exception:  # noqa: BLE001  keep serving the last good policy
                log.exception("bad policy file %s", path)
                if hit:
                    return hit[1]
                raise
            self._cache[brand] = (mtime, versions)
            return versions

    def get(self, brand: str, as_of: date) -> PolicyVersion | None:
        """The policy in force on `as_of`, or None if there is none (then: hand over)."""
        try:
            versions = self._load(brand)
        except Exception:  # noqa: BLE001
            return None
        live = [v for v in versions if v.effective_from <= as_of]
        return live[-1] if live else None


def is_sale_item(rules: dict, item: str, order_month: int | None) -> bool:
    """Aurora's sale rule: an item matching a sale entry, in one of its months."""
    for s in rules.get("sale_items", []):
        if s["match"].lower() in item.lower() and (order_month is None or order_month in s["months"]):
            return True
    return False
