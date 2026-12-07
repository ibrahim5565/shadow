#!/usr/bin/env python3
"""Reconcile Aegis journal net P&L against MT5 deal history.

Usage:
  python scripts/reconcile_journal_mt5.py journal.csv mt5_deals.csv
Assumption: journal.trade_id contains the MT5 position_id. If it does not,
do not interpret matches; provide an explicit mapping before reconciling.
"""
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path


def number(value: str | None) -> Decimal:
    if value is None or value.strip() == "":
        return Decimal("0")
    try:
        result = Decimal(value.strip())
    except InvalidOperation as exc:
        raise ValueError(f"Invalid numeric value: {value!r}") from exc
    if not result.is_finite():
        raise ValueError(f"Non-finite numeric value: {value!r}")
    return result


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"{path} has no CSV header")
        return list(reader)


def reconcile(journal_path: Path, deals_path: Path, tolerance: Decimal):
    journal = read_rows(journal_path)
    deals = read_rows(deals_path)
    required_journal = {"trade_id", "pnl_usd"}
    required_deals = {"position_id", "profit", "commission", "swap"}
    if not required_journal.issubset(journal[0] if journal else set()):
        raise ValueError(f"Journal requires columns: {sorted(required_journal)}")
    if not required_deals.issubset(deals[0] if deals else set()):
        raise ValueError(f"MT5 deals require columns: {sorted(required_deals)}")

    grouped: dict[str, dict[str, Decimal]] = defaultdict(
        lambda: {"profit": Decimal(0), "commission": Decimal(0),
                 "swap": Decimal(0), "fee": Decimal(0), "deals": Decimal(0)}
    )
    for row in deals:
        key = (row.get("position_id") or "").strip()
        if not key:
            continue
        for field in ("profit", "commission", "swap", "fee"):
            grouped[key][field] += number(row.get(field))
        grouped[key]["deals"] += 1

    print("trade_id, journal_net_usd, mt5_profit, mt5_commission, mt5_swap, mt5_fee, mt5_net_usd, difference, status")
    matched = mismatched = missing = 0
    journal_total = mt5_total = Decimal(0)
    for row in journal:
        key = (row.get("trade_id") or "").strip()
        if not key:
            continue
        journal_net = number(row.get("pnl_usd"))
        journal_total += journal_net
        if key not in grouped:
            missing += 1
            print(f"{key},{journal_net},,,,,,,MISSING_MT5_POSITION")
            continue
        parts = grouped[key]
        mt5_net = sum((parts[k] for k in ("profit", "commission", "swap", "fee")), Decimal(0))
        diff = mt5_net - journal_net
        mt5_total += mt5_net
        status = "MATCH" if abs(diff) <= tolerance else "MISMATCH"
        matched += status == "MATCH"
        mismatched += status == "MISMATCH"
        print(f"{key},{journal_net},{parts['profit']},{parts['commission']},{parts['swap']},{parts['fee']},{mt5_net},{diff},{status}")

    print("\nSUMMARY")
    print(f"Journal rows: {len(journal)}")
    print(f"MT5 deal rows: {len(deals)}")
    print(f"Matched: {matched}; mismatched: {mismatched}; missing positions: {missing}")
    print(f"Journal P&L total (all journal rows): {journal_total}")
    print(f"MT5 net total (matched positions only): {mt5_total}")
    print("MT5 net = profit + commission + swap + fee. Confirm broker sign convention and trade_id mapping before conclusions.")
    return 1 if mismatched or missing else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path)
    parser.add_argument("mt5_deals", type=Path)
    parser.add_argument("--tolerance", type=Decimal, default=Decimal("0.01"))
    args = parser.parse_args()
    return reconcile(args.journal, args.mt5_deals, args.tolerance)


if __name__ == "__main__":
    raise SystemExit(main())
