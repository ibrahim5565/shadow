"""AEGIS QUANT AI — position sizing (Section 14).

Supported: fixed fractional risk, ATR-based sizing, volatility targeting,
full Kelly, fractional Kelly and drawdown-adjusted sizing.
Raw model confidence NEVER directly determines lot size.
"""
from __future__ import annotations

import logging
import math
from typing import Iterable, List, Optional, Tuple

import numpy as np

logger = logging.getLogger("quant_ai.risk.sizer")

METHODS = ("fixed_fractional", "atr", "vol_target", "kelly", "fractional_kelly", "drawdown_adjusted")
LOT_STEP = 0.01


def _finite_positive(value: float) -> bool:
    try:
        return math.isfinite(float(value)) and float(value) > 0.0
    except (TypeError, ValueError, OverflowError):
        return False


def _equity_lot(equity: float, risk_usd: float, sl_points: int,
                point_value_per_lot: float, min_lot: float = 0.01) -> float:
    """Floor volume to 0.01 lots; return zero if minimum volume exceeds risk."""
    values = (equity, risk_usd, sl_points, point_value_per_lot, min_lot)
    if not all(_finite_positive(v) for v in values):
        return 0.0

    loss_per_lot = float(sl_points) * float(point_value_per_lot)
    if not _finite_positive(loss_per_lot):
        return 0.0

    raw_lot = float(risk_usd) / loss_per_lot
    if not math.isfinite(raw_lot):
        return 0.0

    # Never round volume upward: the broker's minimum lot must fit inside
    # the risk budget or the correct decision is to skip the trade.
    steps = math.floor((raw_lot + 1e-12) / LOT_STEP)
    min_steps = math.ceil((float(min_lot) - 1e-12) / LOT_STEP)
    if steps < min_steps:
        return 0.0
    return round(steps * LOT_STEP, 8)


def kelly_fraction(win_rate: float, avg_win: float, avg_loss: float,
                   fraction: float = 1.0, prior_weight: int = 100,
                   prior_win: float = 0.5) -> float:
    """Kelly(b* = win/loss ratio) = p - q/b; returns a bounded fraction."""
    try:
        vals = (win_rate, avg_win, avg_loss, fraction, prior_win)
        if not all(math.isfinite(float(v)) for v in vals):
            return 0.0
        if not (0.0 <= win_rate <= 1.0 and avg_win > 0.0 and avg_loss > 0.0
                and 0.0 <= fraction <= 1.0 and 0.0 <= prior_win <= 1.0
                and prior_weight >= 0):
            return 0.0
        n_examples = prior_weight
        p = (win_rate * n_examples + prior_win * prior_weight) / max(n_examples + prior_weight, 1)
        b = avg_win / avg_loss
        kelly = p - (1 - p) / b
        return max(0.0, min(1.0, kelly * fraction))
    except (TypeError, ValueError, OverflowError, ZeroDivisionError):
        return 0.0


class PositionSizer:
    """Pure functions + a small stateful wrapper for Kelly inputs."""

    def __init__(self, method: str = "fixed_fractional"):
        if method not in METHODS:
            raise ValueError(f"unknown sizing method {method!r}")
        self.method = method

    def size(self, *, equity: float, risk_per_trade: float, sl_points: int,
             point_value_per_lot: float = 1.0, atr_points: float = 0.0,
             vol_ratio: float = 1.0, drawdown_pct: float = 0.0,
             kelly: Optional[Tuple[float, float, float]] = None,
             kelly_frac: float = 1.0, min_lot: float = 0.01) -> float:
        """Return risk-bounded broker volume, floored to 0.01 lot.

        point_value_per_lot is account currency lost/gained per point for 1 lot.
        Returns 0.0 when the minimum tradable lot would exceed the risk budget.
        """
        required = (equity, risk_per_trade, sl_points, point_value_per_lot, min_lot)
        if not all(_finite_positive(v) for v in required):
            return 0.0
        if float(risk_per_trade) > 1.0:
            return 0.0
        optional = (atr_points, vol_ratio, drawdown_pct, kelly_frac)
        try:
            if not all(math.isfinite(float(v)) for v in optional):
                return 0.0
        except (TypeError, ValueError, OverflowError):
            return 0.0
        if float(atr_points) < 0 or float(vol_ratio) <= 0 or not 0 <= float(drawdown_pct) <= 1:
            return 0.0

        risk_usd = float(equity) * float(risk_per_trade)

        # Kelly inputs = (win_rate, average_win, average_loss).
        if kelly is not None and self.method in ("kelly", "fractional_kelly"):
            if len(kelly) != 3:
                return 0.0
            win_rate, avg_win, avg_loss = kelly
            frac = float(kelly_frac) if self.method == "fractional_kelly" else 1.0
            f = kelly_fraction(win_rate, avg_win, avg_loss, frac)
            risk_usd *= f

        if self.method == "atr" and atr_points > 0:
            scale = max(0.25, min(2.0, float(sl_points) / (float(atr_points) + 1e-9)))
            risk_usd *= scale
        elif self.method == "vol_target":
            risk_usd *= max(0.25, min(2.0, 1.0 / float(vol_ratio)))
        elif self.method == "drawdown_adjusted":
            risk_usd *= max(0.0, 1.0 - float(drawdown_pct))

        return _equity_lot(equity, risk_usd, sl_points,
                           point_value_per_lot, min_lot)


def kelly_from_history(pnls: Iterable[float], fraction: float = 1.0) -> Tuple[float, float, float]:
    """Estimate (win_rate, avg_win, avg_loss) from finite PnL observations."""
    arr = np.asarray(list(pnls), dtype=float)
    arr = arr[np.isfinite(arr)]
    if len(arr) < 10:
        return 0.5, 0.01, 0.01
    wins = arr[arr > 0]
    losses = arr[arr < 0]
    wr = len(wins) / len(arr)
    avg_win = float(wins.mean()) if len(wins) else 0.01
    avg_loss = float(abs(losses.mean())) if len(losses) else 0.01
    return wr, avg_win, avg_loss
