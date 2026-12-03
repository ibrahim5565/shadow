"""Validation helpers for broker-reported closed-trade history."""


def has_complete_trade_history(deals, *, entry_code, exit_code) -> bool:
    """Return True only when history contains at least one entry and one exit.

    Empty, unavailable, or incomplete MT5 history must never be interpreted as
    a zero-PnL trade or fed into learning/performance/risk statistics.
    """
    if not deals:
        return False
    try:
        has_entry = any(getattr(deal, "entry", None) == entry_code for deal in deals)
        has_exit = any(getattr(deal, "entry", None) == exit_code for deal in deals)
    except (TypeError, AttributeError):
        return False
    return has_entry and has_exit
