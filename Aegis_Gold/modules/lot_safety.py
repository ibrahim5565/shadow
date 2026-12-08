"""Pure lot-boundary checks shared by sizing and the MT5 dispatch gate."""
from __future__ import annotations

import math


def clamp_lot_override(override: float, symbol_max_lot: float) -> float | None:
    """Clamp a positive manual override; return None when no override is active."""
    try:
        override_value = float(override)
        cap = float(symbol_max_lot)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(cap) or cap <= 0 or not math.isfinite(override_value):
        return 0.0
    if override_value <= 0:
        return None
    return min(override_value, cap)


def validate_order_lot(lot: float, symbol_max_lot: float) -> tuple[bool, str]:
    try:
        value = float(lot)
        cap = float(symbol_max_lot)
    except (TypeError, ValueError):
        return False, "LOT_NOT_NUMERIC"
    if not math.isfinite(value) or value <= 0:
        return False, "LOT_NON_POSITIVE_OR_NONFINITE"
    if not math.isfinite(cap) or cap <= 0:
        return False, "SYMBOL_LOT_CAP_INVALID"
    if value > cap:
        return False, "LOT_ABOVE_SYMBOL_CAP"
    return True, "LOT_VALID"
