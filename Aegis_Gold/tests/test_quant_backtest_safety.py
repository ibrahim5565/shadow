"""Causal timing and execution-cost tests for the quant backtester."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from quant_ai.predictions import Direction
from quant_ai.validation.backtest_engine import BacktestConfig, BacktestEngine


class OneSignalModel:
    name = "one_signal"

    def __init__(self, direction=Direction.UP):
        self.direction = direction
        self.calls = 0

    def predict(self, window, horizon):
        self.calls += 1
        if self.calls == 1:
            return SimpleNamespace(direction=self.direction)
        return SimpleNamespace(direction=Direction.FLAT)


def _bars():
    rows = []
    for i in range(70):
        op = 100.0
        hi = 100.5
        lo = 99.5
        close = 100.0
        if i == 61:
            op, hi, lo, close = 102.0, 103.0, 101.0, 102.5
        if i == 62:
            op, hi, lo, close = 122.0, 123.0, 121.0, 122.5
        rows.append({"open": op, "high": hi, "low": lo, "close": close})
    return pd.DataFrame(rows)


def test_backtest_enters_next_bar_open_and_deducts_all_configured_costs():
    cfg = BacktestConfig(initial_cash=10000.0, spread_points=5.0,
                         commission_per_lot=0.0, slippage_points=2,
                         point=1.0, point_value_per_lot=1.0,
                         min_sl_points=10, max_sl_points=10,
                         min_tp_points=20, max_tp_points=20,
                         risk_per_trade=0.01)
    model = OneSignalModel()
    result = BacktestEngine(cfg).run(model, _bars(), horizon=1)
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade["signal_bar"] == 60
    assert trade["entry_bar"] == 61
    assert trade["entry"] == 102.0
    assert trade["gross_points"] == 20.0
    assert trade["spread_cost_points"] == 5.0
    assert trade["slippage_cost_points"] == 2.0
    assert trade["pnl"] == pytest.approx(130.0)


def test_backtest_skips_trade_when_minimum_lot_would_exceed_risk_budget():
    cfg = BacktestConfig(initial_cash=100.0, spread_points=0.0,
                         commission_per_lot=0.0, slippage_points=0,
                         point=1.0, point_value_per_lot=100.0,
                         min_sl_points=10, max_sl_points=10,
                         min_tp_points=20, max_tp_points=20,
                         risk_per_trade=0.001)
    result = BacktestEngine(cfg).run(OneSignalModel(), _bars(), horizon=1)
    assert result.trades == []
    assert result.pnls == []


@pytest.mark.parametrize("bad", [0.0, -1.0, float("nan"), float("inf")])
def test_backtest_rejects_invalid_point_value(bad):
    with pytest.raises(ValueError):
        BacktestEngine(BacktestConfig(point_value_per_lot=bad))


def test_backtest_rejects_nonfinite_ohlc():
    bars = _bars()
    bars.loc[10, "close"] = float("nan")
    cfg = BacktestConfig()
    with pytest.raises(ValueError):
        BacktestEngine(cfg).run(OneSignalModel(), bars)
