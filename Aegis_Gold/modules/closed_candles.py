"""Shared MT5 candle retrieval contract: never include the forming bar."""


def copy_closed_rates(mt5_api, symbol: str, timeframe: int, count: int):
    """Fetch bars starting at MT5 shift 1 (the newest fully closed candle).

    MT5 shift 0 is the currently forming candle. Keeping this rule in one
    helper prevents timeframe-specific readers from accidentally using it.
    """
    if type(count) is not int or count <= 0:
        raise ValueError("count must be a positive integer")
    rates = mt5_api.copy_rates_from_pos(symbol, timeframe, 1, count)
    return rates if rates is not None and len(rates) > 0 else []
