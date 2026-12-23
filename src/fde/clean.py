"""CLI: python -m fde.clean PATH_TO_orders.csv [--out build/]

Writes cleaned_orders.json, cleaning_report.json and cleaning_report.md.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from fde.cleaning import build_report, clean_orders, report_markdown


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Clean the client's orders export.")
    ap.add_argument("orders_csv")
    ap.add_argument("--out", default="build", help="output directory (default: build)")
    args = ap.parse_args(argv)

    result = clean_orders(args.orders_csv)
    report = build_report(result)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "cleaned_orders.json").write_text(
        json.dumps([o.to_json() for o in result.orders], indent=2, ensure_ascii=False))
    (out / "cleaning_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    (out / "cleaning_report.md").write_text(report_markdown(report))
    print(report_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
