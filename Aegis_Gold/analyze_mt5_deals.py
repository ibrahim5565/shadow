#!/usr/bin/env python3
"""Read-only MT5 deal analytics.

This script never imports Aegis trading modules and never submits orders.
It accepts a MetaTrader 5 deal CSV export, or reads account history through
the read-only MetaTrader5.history_deals_get API when --mt5 is selected.

CSV timestamps should be UTC. Required columns:
position_id,time,symbol,type,entry,volume,profit,commission,swap,fee,reason
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


BUY = 0
SELL = 1
ENTRY_IN = 0
ENTRY_OUT = 1
ENTRY_INOUT = 2
ENTRY_OUT_BY = 3
EXIT_ENTRIES = {ENTRY_OUT, ENTRY_INOUT, ENTRY_OUT_BY}


def _number(value, default=0.0):
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def _timestamp(value):
    if isinstance(value, (int, float)) or str(value).strip().replace(".", "", 1).isdigit():
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    raw = str(value).strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        parsed = datetime.strptime(raw, "%Y.%m.%d %H:%M:%S")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _normalise_record(record):
    def get(name, default=None):
        if isinstance(record, dict):
            return record.get(name, default)
        return getattr(record, name, default)

    position_id = get("position_id")
    if position_id in (None, "", 0, "0"):
        return None
    try:
        position_id = int(position_id)
    except (TypeError, ValueError):
        return None
    try:
        timestamp = _timestamp(get("time"))
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    deal_type = int(_number(get("type"), -1))
    entry = int(_number(get("entry"), -1))
    return {
        "position_id": position_id,
        "time": timestamp,
        "symbol": str(get("symbol", "UNKNOWN") or "UNKNOWN"),
        "type": deal_type,
        "entry": entry,
        "volume": abs(_number(get("volume"))),
        "profit": _number(get("profit")),
        "commission": _number(get("commission")),
        "swap": _number(get("swap")),
        "fee": _number(get("fee")),
        "reason": str(get("reason", "UNKNOWN") or "UNKNOWN"),
    }


def load_csv(path):
    with open(path, "r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        required = {"position_id", "time", "symbol", "type", "entry", "volume",
                    "profit", "commission", "swap"}
        missing = required.difference(reader.fieldnames or [])
        if missing:
            raise ValueError("CSV missing required columns: " + ", ".join(sorted(missing)))
        return [row for row in (_normalise_record(r) for r in reader) if row is not None]


def load_mt5_history(start, end):
    try:
        import MetaTrader5 as mt5
    except ImportError as exc:
        raise RuntimeError("MetaTrader5 package is unavailable; use --csv on this platform") from exc
    if not mt5.initialize():
        raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
    try:
        records = mt5.history_deals_get(start, end)
        if records is None:
            raise RuntimeError(f"MT5 history_deals_get failed: {mt5.last_error()}")
        normalised = [row for row in (_normalise_record(d) for d in records) if row is not None]
        open_positions = mt5.positions_get()
        open_ids = {int(p.ticket) for p in open_positions or []}
        return [row for row in normalised if row["position_id"] not in open_ids]
    finally:
        mt5.shutdown()


def aggregate_positions(deals):
    grouped = defaultdict(list)
    for deal in deals:
        grouped[deal["position_id"]].append(deal)

    positions = []
    for position_id, rows in grouped.items():
        rows.sort(key=lambda r: r["time"])
        entries = [r for r in rows if r["entry"] == ENTRY_IN]
        exits = [r for r in rows if r["entry"] in EXIT_ENTRIES]
        if not entries or not exits:
            continue

        # For ordinary MT5 hedging positions, signed deal volume reaches zero
        # only after the position is fully closed. Partial exits remain open.
        signed_volume = sum(
            (r["volume"] if r["type"] == BUY else -r["volume"])
            for r in rows if r["type"] in (BUY, SELL)
        )
        if abs(signed_volume) > 1e-8:
            continue

        entry = entries[0]
        exit_deal = exits[-1]
        net = sum(r["profit"] + r["commission"] + r["swap"] + r["fee"] for r in rows)
        positions.append({
            "position_id": position_id,
            "symbol": entry["symbol"],
            "direction": "BUY" if entry["type"] == BUY else "SELL" if entry["type"] == SELL else "UNKNOWN",
            "open_time": entry["time"],
            "close_time": exit_deal["time"],
            "hold_seconds": max(0.0, (exit_deal["time"] - entry["time"]).total_seconds()),
            "close_hour_utc": exit_deal["time"].hour,
            "close_reason": exit_deal["reason"],
            "profit": sum(r["profit"] for r in rows),
            "commission": sum(r["commission"] for r in rows),
            "swap": sum(r["swap"] for r in rows),
            "fee": sum(r["fee"] for r in rows),
            "net_pnl": net,
        })
    return sorted(positions, key=lambda p: p["close_time"])


def _group_summary(positions, key):
    groups = defaultdict(list)
    for p in positions:
        groups[str(p[key])].append(p)
    result = {}
    for label, rows in sorted(groups.items()):
        wins = [p["net_pnl"] for p in rows if p["net_pnl"] > 0]
        losses = [p["net_pnl"] for p in rows if p["net_pnl"] < 0]
        result[label] = {
            "positions": len(rows),
            "net_pnl": round(sum(p["net_pnl"] for p in rows), 2),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate_pct": round(100 * len(wins) / len(rows), 2) if rows else 0.0,
        }
    return result


def analyse(positions, initial_equity=None):
    count = len(positions)
    wins = [p["net_pnl"] for p in positions if p["net_pnl"] > 0]
    losses = [p["net_pnl"] for p in positions if p["net_pnl"] < 0]
    breakeven = sum(p["net_pnl"] == 0 for p in positions)
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    cumulative = 0.0
    peak = 0.0
    max_drawdown = 0.0
    for p in positions:
        cumulative += p["net_pnl"]
        peak = max(peak, cumulative)
        max_drawdown = max(max_drawdown, peak - cumulative)

    under_five = [p for p in positions if p["net_pnl"] < 0 and p["hold_seconds"] < 300]
    total_net = sum(p["net_pnl"] for p in positions)
    summary = {
        "closed_positions": count,
        "per_position": [
            {
                "position_id": p["position_id"],
                "symbol": p["symbol"],
                "direction": p["direction"],
                "open_time_utc": p["open_time"].isoformat(),
                "close_time_utc": p["close_time"].isoformat(),
                "hold_seconds": round(p["hold_seconds"], 2),
                "profit": round(p["profit"], 2),
                "commission": round(p["commission"], 2),
                "swap": round(p["swap"], 2),
                "fee": round(p["fee"], 2),
                "net_pnl": round(p["net_pnl"], 2),
                "close_reason": p["close_reason"],
            }
            for p in positions
        ],
        "net_pnl": round(total_net, 2),
        "gross_profit": round(gross_profit, 2),
        "gross_loss": round(-gross_loss, 2),
        "win_rate_pct": round(100 * len(wins) / count, 2) if count else 0.0,
        "profit_factor": round(gross_profit / gross_loss, 4) if gross_loss else None,
        "expectancy_per_position": round(total_net / count, 4) if count else None,
        "average_win": round(sum(wins) / len(wins), 4) if wins else None,
        "average_loss": round(sum(losses) / len(losses), 4) if losses else None,
        "breakeven_positions": breakeven,
        "max_drawdown_currency": round(max_drawdown, 2),
        "max_drawdown_pct_of_initial_equity": (
            round(100 * max_drawdown / initial_equity, 4)
            if initial_equity and initial_equity > 0 else None
        ),
        "average_hold_seconds": round(sum(p["hold_seconds"] for p in positions) / count, 2) if count else None,
        "losses_closed_under_5_minutes": len(under_five),
        "under_5m_loss_net_pnl": round(sum(p["net_pnl"] for p in under_five), 2),
        "by_symbol": _group_summary(positions, "symbol"),
        "by_direction": _group_summary(positions, "direction"),
        "by_close_hour_utc": _group_summary(positions, "close_hour_utc"),
        "by_close_reason": _group_summary(positions, "close_reason"),
    }
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--csv", type=Path, help="Read-only MT5 deals CSV export")
    source.add_argument("--mt5", action="store_true", help="Read history from the already logged-in MT5 terminal")
    parser.add_argument("--start", help="MT5 history start (ISO-8601 UTC); default 1970-01-01")
    parser.add_argument("--end", help="MT5 history end (ISO-8601 UTC); default now")
    parser.add_argument("--initial-equity", type=float, help="Optional equity denominator for drawdown percentage")
    args = parser.parse_args()

    if args.csv:
        deals = load_csv(args.csv)
    else:
        start = _timestamp(args.start) if args.start else datetime(1970, 1, 1, tzinfo=timezone.utc)
        end = _timestamp(args.end) if args.end else datetime.now(timezone.utc)
        deals = load_mt5_history(start, end)

    positions = aggregate_positions(deals)
    print(json.dumps(analyse(positions, args.initial_equity), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2)
