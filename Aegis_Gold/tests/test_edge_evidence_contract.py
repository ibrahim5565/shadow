"""Contract tests for the evidence-backed authorization boundary."""
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(Path(__file__).parent))

import brain.brain as brain_module
from edge_evidence_test_support import synthetic_edge_evidence_patch


class _AllowRiskManager:
    def can_trade(self, session="LONDON", symbol="", direction="", current_equity=0.0):
        return current_equity > 0

    def is_daily_loss_limit_reached(self, current_equity):
        return False


def _candidate_decision():
    return brain_module.Decision(
        action="TRADE",
        direction="BUY",
        pattern_direction="BUY",
        lot=0.01,
        tp_points=300,
        sl_points=150,
        confidence=80,
        reason="test candidate",
        pattern="TEST_BULLISH_PATTERN",
        rr_ratio=2.0,
        signal_source="PATTERN_ENGINE",
        entry_price=2500.0,
        signal_timestamp=time.time() - 300.0,
    )


def _attach(decision):
    return brain_module._attach_authorization(
        decision=decision,
        symbol="XAUUSD",
        candles_m5=[],
        spread=10.0,
        point=0.01,
        risk_mgr=_AllowRiskManager(),
        lot=0.01,
        source_path="TEST_ONLY",
        signal_type="TEST_PATTERN",
        session="LONDON",
        current_equity=10000.0,
    )


def test_missing_edge_evidence_returns_wait_no_edge_evidence():
    decision = _attach(_candidate_decision())

    assert decision.action == "WAIT"
    assert "WAIT_NO_EDGE_EVIDENCE" in decision.reason
    assert decision.trade_authorization is None


def test_test_only_synthetic_edge_evidence_reaches_downstream_authorization():
    with synthetic_edge_evidence_patch():
        decision = _attach(_candidate_decision())

    assert decision.action == "TRADE"
    assert decision.trade_authorization is not None
    assert decision.trade_authorization.authorized is True
    assert decision.edge_evidence_id == "TEST_ONLY_SYNTHETIC_OOS_EDGE"
    assert decision.cost_model_id == "TEST_ONLY_SYNTHETIC_BROKER_COST_MODEL"
