"""Fail-closed demo-account execution authorization (disabled by default)."""
from __future__ import annotations

import math
import os


def demo_execution_permission(mt5, settings, symbol: str, environ=None) -> tuple[bool, str]:
    """Authorize only an explicit DEMO opt-in with verified broker identity and limits.

    This helper is an additional gate, not an override for EXECUTION_ENABLED.
    """
    env = os.environ if environ is None else environ
    if env.get("AEGIS_DEMO_EXECUTION") != "1":
        return False, "DEMO_EXECUTION_ENV_SWITCH_OFF"
    if getattr(settings, "EXECUTION_ENABLED", False) is not True:
        return False, "PROJECT_EXECUTION_ENABLED_FALSE"
    if getattr(settings, "DEMO_MODE", False) is not True:
        return False, "DEMO_MODE_FALSE"

    try:
        account = mt5.account_info()
    except Exception:
        account = None
    if account is None:
        return False, "MT5_ACCOUNT_INFO_UNAVAILABLE"

    demo_mode = getattr(mt5, "ACCOUNT_TRADE_MODE_DEMO", None)
    if demo_mode is None or getattr(account, "trade_mode", None) != demo_mode:
        return False, "MT5_ACCOUNT_NOT_DEMO"

    expected_server = str(getattr(settings, "MT5_SERVER", "") or "").strip()
    actual_server = str(getattr(account, "server", "") or "").strip()
    if not expected_server or not actual_server or actual_server.casefold() != expected_server.casefold():
        return False, "MT5_SERVER_MISMATCH"

    try:
        daily_cap = int(settings.DAILY_ORDER_CAP)
        spread_ratio = float(settings.MAX_SPREAD_TO_SL_RATIO)
        cooldown = int(settings.STOPOUT_COOLDOWN_SEC)
        symbol_cap = float(settings.get_symbol_config(symbol)["max_lot"])
    except Exception:
        return False, "SAFETY_LIMIT_CONFIGURATION_UNAVAILABLE"
    if daily_cap <= 0 or cooldown < 0:
        return False, "SAFETY_LIMIT_CONFIGURATION_INVALID"
    if not math.isfinite(spread_ratio) or spread_ratio <= 0:
        return False, "SPREAD_LIMIT_CONFIGURATION_INVALID"
    if not math.isfinite(symbol_cap) or symbol_cap <= 0:
        return False, "SYMBOL_MAX_LOT_CONFIGURATION_INVALID"
    if getattr(settings, "NEWS_GATE_ENABLED", False) is not True:
        return False, "NEWS_GATE_NOT_ENABLED"

    return True, "DEMO_EXECUTION_PRECONDITIONS_MET"
