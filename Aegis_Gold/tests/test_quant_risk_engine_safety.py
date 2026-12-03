"""Fail-closed tests for quant position sizing and risk inputs."""
import os
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from quant_ai.config import QAIConfig
from quant_ai.risk.position_sizer import PositionSizer
from quant_ai.risk.risk_engine import RiskManager


def test_sizer_never_rounds_volume_up_over_risk_budget():
    sizer = PositionSizer("fixed_fractional")
    lot = sizer.size(equity=1000.0, risk_per_trade=0.01,
                     sl_points=150, point_value_per_lot=1.0)
    assert lot == 0.06
    assert lot * 150 <= 10.0


def test_sizer_skips_when_minimum_lot_exceeds_risk_budget():
    sizer = PositionSizer("fixed_fractional")
    lot = sizer.size(equity=100.0, risk_per_trade=0.001,
                     sl_points=100, point_value_per_lot=1.0)
    assert lot == 0.0


@pytest.mark.parametrize("bad_value", [0.0, -1.0, float("nan"), float("inf")])
def test_sizer_rejects_invalid_risk_inputs(bad_value):
    sizer = PositionSizer("fixed_fractional")
    assert sizer.size(equity=bad_value, risk_per_trade=0.01,
                      sl_points=100, point_value_per_lot=1.0) == 0.0


def _risk_manager():
    cfg = QAIConfig()
    cfg.sizing_method = "fixed_fractional"
    return RiskManager(cfg)


def _valid_kwargs():
    return dict(symbol="XAUUSD", direction="UP", equity=10000.0,
                spread_pts=5.0, point=0.01, point_value_per_lot=1.0,
                atr_points=100.0, vol_ratio=1.0, vol_percentile=0.5,
                session="LONDON", sl_points=150, min_sl=60, max_sl=400,
                tp_points=300, min_tp=100)


@pytest.mark.parametrize("bad_spread", [0.0, -1.0, float("nan"), float("inf")])
def test_risk_engine_blocks_missing_or_invalid_spread(bad_spread):
    risk = _risk_manager()
    args = _valid_kwargs()
    args["spread_pts"] = bad_spread
    decision = risk.evaluate(**args)
    assert not decision.allowed
    assert "spread" in decision.reason or "spread_pts" in decision.reason


def test_risk_engine_allows_valid_bounded_inputs_and_lot_is_risk_limited():
    risk = _risk_manager()
    decision = risk.evaluate(**_valid_kwargs())
    assert decision.allowed
    assert decision.lot_size > 0
    assert decision.lot_size * decision.sl_points <= 100.0 + 1e-9


def test_trade_result_ignores_nonfinite_pnl():
    risk = _risk_manager()
    risk.on_trade_result(float("nan"))
    assert risk.daily_pnl == 0.0
    assert risk.daily_trades == 0
