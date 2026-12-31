"""Validation and aggregation for MT5 position deal history."""
import math


def has_complete_trade_history(deals, *, entry_code, exit_code) -> bool:
    if not deals:
        return False
    try:
        return (any(getattr(d, "entry", None) == entry_code for d in deals)
                and any(getattr(d, "entry", None) == exit_code for d in deals))
    except (TypeError, AttributeError):
        return False


def reconcile_position_deals(deals, *, entry_code, exit_code, buy_code, sell_code):
    """Deduplicate broker deal tickets and aggregate volume-weighted fills and cash costs."""
    if not deals:
        raise ValueError("deal history is empty")
    unique = {}
    for deal in deals:
        ticket = getattr(deal, "ticket", None)
        if type(ticket) is not int or ticket <= 0:
            raise ValueError("every deal must have a positive deal ticket")
        if ticket in unique:
            if unique[ticket] != deal:
                raise ValueError("conflicting records share a deal ticket")
            continue
        unique[ticket] = deal
    ordered = sorted(unique.values(), key=lambda d: (float(d.time), int(d.ticket)))
    entries = [d for d in ordered if d.entry == entry_code]
    exits = [d for d in ordered if d.entry == exit_code]
    if not entries or not exits:
        raise ValueError("history must contain entry and exit deals")

    def weighted(items, label):
        total = sum(float(getattr(d, "volume", 0)) for d in items)
        if not math.isfinite(total) or total <= 0:
            raise ValueError("%s volume is invalid" % label)
        value = sum(float(d.volume) * float(d.price) for d in items)
        if any(not math.isfinite(float(d.price)) or float(d.price) <= 0 for d in items):
            raise ValueError("%s price is invalid" % label)
        return value / total, total

    entry_price, entry_volume = weighted(entries, "entry")
    exit_price, exit_volume = weighted(exits, "exit")
    if abs(entry_volume - exit_volume) > max(1e-8, entry_volume * 1e-6):
        raise ValueError("entry and exit volumes do not reconcile")
    types = {getattr(d, "type", None) for d in entries}
    if types == {buy_code}:
        direction = "BUY"
    elif types == {sell_code}:
        direction = "SELL"
    else:
        raise ValueError("entry deals have mixed or unknown directions")

    def total(field):
        values = [float(getattr(d, field, 0.0) or 0.0) for d in ordered]
        if any(not math.isfinite(v) for v in values):
            raise ValueError("non-finite %s" % field)
        return sum(values)

    first, last = entries[0], exits[-1]
    duration = float(last.time) - float(first.time)
    if duration < 0:
        raise ValueError("exit time precedes entry time")
    return {
        "deal_ids": tuple(sorted(unique)),
        "entry_price": entry_price, "exit_price": exit_price,
        "entry_volume": entry_volume, "exit_volume": exit_volume,
        "direction": direction, "gross_profit": total("profit"),
        "commission": total("commission"), "swap": total("swap"), "fee": total("fee"),
        "net_profit": total("profit") + total("commission") + total("swap") + total("fee"),
        "duration_sec": max(0.1, duration),
        "exit_reason": getattr(last, "comment", "") or "TargetProfit",
        "first_entry_deal": first, "last_exit_deal": last,
    }
