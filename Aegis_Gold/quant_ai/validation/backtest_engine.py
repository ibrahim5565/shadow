"""AEGIS QUANT AI — conservative, cost-aware causal backtest.

The model sees bars through signal bar t. Entry is at the next bar's open.
Spread, entry slippage and round-trip commission are charged. If the minimum
lot would exceed the risk budget, the trade is skipped rather than upsized.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import List, Optional

import numpy as np
import pandas as pd

from quant_ai.validation.metrics import trade_metrics

logger = logging.getLogger("quant_ai.validation.backtest")


@dataclass
class BacktestResult:
    pnls: List[float] = field(default_factory=list)
    trades: List[dict] = field(default_factory=list)

    def summary(self) -> dict:
        return {"model": None} | trade_metrics(self.pnls)


@dataclass
class BacktestConfig:
    initial_cash: float = 10000.0
    spread_points: float = 1.0        # Full bid/ask spread in points
    commission_per_lot: float = 7.0   # Round-trip commission per standard lot
    slippage_points: int = 1          # Adverse entry slippage in points
    point: float = 0.00001
    point_value_per_lot: float = 1.0  # Account currency per point for 1 lot
    min_sl_points: int = 10
    max_sl_points: int = 1000
    min_tp_points: int = 0
    max_tp_points: int = 5000
    vol_ratio_cap: float = 4.0
    risk_per_trade: float = 0.01
    max_hold_bars: int = 30


class BacktestEngine:
    def __init__(self, cfg: BacktestConfig):
        self.cfg = cfg
        positive = {
            "initial_cash": cfg.initial_cash,
            "point": cfg.point,
            "point_value_per_lot": cfg.point_value_per_lot,
            "min_sl_points": cfg.min_sl_points,
            "max_sl_points": cfg.max_sl_points,
            "max_tp_points": cfg.max_tp_points,
            "vol_ratio_cap": cfg.vol_ratio_cap,
            "max_hold_bars": cfg.max_hold_bars,
        }
        if any(not math.isfinite(float(v)) or float(v) <= 0 for v in positive.values()):
            raise ValueError("Backtest config contains non-positive or non-finite required values")
        nonnegative = {
            "spread_points": cfg.spread_points,
            "commission_per_lot": cfg.commission_per_lot,
            "slippage_points": cfg.slippage_points,
            "min_tp_points": cfg.min_tp_points,
        }
        if any(not math.isfinite(float(v)) or float(v) < 0 for v in nonnegative.values()):
            raise ValueError("Backtest costs and minimum TP must be finite and non-negative")
        if cfg.min_sl_points > cfg.max_sl_points or cfg.min_tp_points > cfg.max_tp_points:
            raise ValueError("Backtest stop/target bounds are inverted")
        if not math.isfinite(float(cfg.risk_per_trade)) or not 0 < cfg.risk_per_trade <= 1:
            raise ValueError("risk_per_trade must be finite and in (0, 1]")

    def run(self, model, df: pd.DataFrame, horizon: int = 1, step: int = 1,
            symbol: str = "XAUUSD", timeframe: str = "M5",
            direction_override: Optional[str] = None) -> BacktestResult:
        """Replay chronologically without exposing future bars to the model."""
        result = BacktestResult()
        if df is None or len(df) < 62:
            return result
        required = ("open", "high", "low", "close")
        if any(col not in df.columns for col in required):
            raise ValueError("Backtest data must contain open, high, low and close")
        prices = df[list(required)].astype(float).to_numpy()
        if not np.isfinite(prices).all():
            raise ValueError("Backtest OHLC data contains NaN or infinity")
        if np.any(prices[:, 1] < prices[:, 2]):
            raise ValueError("Backtest data contains high below low")
        if int(horizon) <= 0 or int(step) <= 0:
            raise ValueError("horizon and step must be positive")
        if direction_override is not None and direction_override not in ("BUY", "SELL"):
            raise ValueError("direction_override must be BUY or SELL")

        cash = float(self.cfg.initial_cash)
        n = len(df)
        min_bars = 60
        i = min_bars

        while i < n - 2:
            # Strictly causal: the model sees no bar after signal index i.
            window = df.iloc[: i + 1]
            try:
                pred = model.predict(window, horizon)
                raw_direction = getattr(pred.direction, "value", pred.direction)
            except Exception as exc:
                logger.warning("backtest model error at %d: %s", i, exc)
                i += step
                continue

            if raw_direction not in ("UP", "DOWN"):
                i += step
                continue
            side = direction_override or ("BUY" if raw_direction == "UP" else "SELL")

            # The signal is known only after bar i closes. Do not fill at that
            # same close; use the next bar's open to avoid optimistic timing.
            entry_bar = i + 1
            entry = float(df["open"].iloc[entry_bar])
            sl_pts = min(self.cfg.max_sl_points,
                         max(self.cfg.min_sl_points, 25))
            tp_pts = min(self.cfg.max_tp_points,
                         max(self.cfg.min_tp_points, sl_pts * 2))
            if tp_pts <= 0:
                i += step
                continue

            returns = df["close"].pct_change()
            recent_vol = float(returns.iloc[max(0, i - 20):i + 1].std())
            baseline_vol = float(returns.iloc[max(0, i - 60):i].std())
            recent_vol = recent_vol if math.isfinite(recent_vol) and recent_vol > 0 else 0.001
            baseline_vol = baseline_vol if math.isfinite(baseline_vol) and baseline_vol > 0 else 0.001
            vol_ratio = min(self.cfg.vol_ratio_cap, max(0.5, recent_vol / baseline_vol))

            risk_usd = cash * self.cfg.risk_per_trade / vol_ratio
            loss_per_lot = sl_pts * self.cfg.point_value_per_lot
            raw_lot = risk_usd / loss_per_lot
            # Floor to the 0.01-lot step; never force a minimum lot that
            # breaches the risk budget.
            lot = math.floor((raw_lot + 1e-12) / 0.01) * 0.01
            if lot < 0.01:
                i += step
                continue

            if side == "BUY":
                sl_price = entry - sl_pts * self.cfg.point
                tp_price = entry + tp_pts * self.cfg.point
            else:
                sl_price = entry + sl_pts * self.cfg.point
                tp_price = entry - tp_pts * self.cfg.point

            exit_bar = None
            exit_price = None
            last_bar = min(entry_bar + self.cfg.max_hold_bars - 1, n - 1)
            for j in range(entry_bar, last_bar + 1):
                op = float(df["open"].iloc[j])
                hi = float(df["high"].iloc[j])
                lo = float(df["low"].iloc[j])
                close = float(df["close"].iloc[j])

                if side == "BUY":
                    # A gap through the stop fills at the worse opening price.
                    if op <= sl_price:
                        exit_bar, exit_price = j, op
                        break
                    if lo <= sl_price:
                        exit_bar, exit_price = j, sl_price
                        break
                    if hi >= tp_price:
                        exit_bar, exit_price = j, tp_price
                        break
                else:
                    if op >= sl_price:
                        exit_bar, exit_price = j, op
                        break
                    if hi >= sl_price:
                        exit_bar, exit_price = j, sl_price
                        break
                    if lo <= tp_price:
                        exit_bar, exit_price = j, tp_price
                        break

                if j == last_bar:
                    exit_bar, exit_price = j, close

            if exit_bar is None or exit_price is None:
                i += step
                continue

            gross_points = ((exit_price - entry) / self.cfg.point
                            if side == "BUY"
                            else (entry - exit_price) / self.cfg.point)
            total_cost_points = float(self.cfg.spread_points) + float(self.cfg.slippage_points)
            pnl = ((gross_points - total_cost_points) * lot * self.cfg.point_value_per_lot
                   - float(self.cfg.commission_per_lot) * lot)
            cash += pnl
            result.pnls.append(float(pnl))
            result.trades.append({
                "signal_bar": i, "entry_bar": entry_bar, "exit_bar": exit_bar,
                "side": side, "entry": entry, "exit": exit_price,
                "lot": lot, "gross_points": gross_points,
                "spread_cost_points": float(self.cfg.spread_points),
                "slippage_cost_points": float(self.cfg.slippage_points),
                "commission_per_lot": float(self.cfg.commission_per_lot),
                "pnl": float(pnl), "sl": sl_price, "tp": tp_price,
            })
            i = exit_bar + 1

        return result
