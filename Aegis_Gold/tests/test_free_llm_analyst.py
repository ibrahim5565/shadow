"""Free/offline-only analyst regression tests."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from brain.llm_analyst import LLMTradingAnalyst


def _empty_context():
    return (
        {
            "lstm": {"direction": None, "probability": None},
            "transformer": {"direction": None, "probability": None},
            "rl_agent": {"action": "unavailable", "confidence": None},
            "statistical_model": {"direction": None, "volatility_forecast": None},
        },
        {
            "trade_count": 0,
            "reason_code_historical_win_rate": None,
            "profit_factor": None,
            "current_drawdown_pct": None,
            "recent_sharpe": None,
            "ev_per_trade": None,
        },
        {
            "symbol": "XAUUSD",
            "volatility_regime": "UNKNOWN",
            "order_flow_imbalance": None,
            "liquidity_score": None,
            "current_spread": 30.0,
            "estimated_slippage": None,
        },
        {"htf_bias": None, "mtf_zone": None, "ltf_trigger": None, "smc_context": None},
        {"max_position_size": 0.0, "cooldown_flag": False, "daily_trade_count": 0, "daily_trade_limit": 3},
    )


def test_analyst_source_has_no_paid_cloud_provider_fallbacks():
    source = (ROOT / "brain" / "llm_analyst.py").read_text(encoding="utf-8").lower()
    for provider in ("anthropic", "gemini", "openai", "google.generativeai"):
        assert provider not in source


def test_offline_consensus_handles_unavailable_evidence_without_inventing_stats():
    analyst = LLMTradingAnalyst()
    quant, performance, microstructure, structure, risk = _empty_context()
    thought, verdict = analyst._consensus_fallback(
        quant, performance, microstructure, structure, risk
    )
    assert verdict["historical_edge"] == "neutral"
    assert verdict["model_agreement_count"] == "0/4"
    assert verdict["recommendation"] == "reject"
    assert "unavailable" in thought.lower()


def test_analyze_trade_uses_deterministic_fallback_when_local_server_is_disabled():
    analyst = LLMTradingAnalyst()
    original = set(LLMTradingAnalyst._disabled_providers)
    try:
        LLMTradingAnalyst._disabled_providers.add("local")
        quant, performance, microstructure, structure, risk = _empty_context()
        _, verdict = analyst.analyze_trade(
            quant, performance, microstructure, structure, risk
        )
        assert verdict["recommendation"] == "reject"
        assert verdict["historical_edge"] == "neutral"
    finally:
        LLMTradingAnalyst._disabled_providers.clear()
        LLMTradingAnalyst._disabled_providers.update(original)


def test_strong_model_agreement_cannot_approve_without_setup_specific_oos_edge():
    analyst = LLMTradingAnalyst()
    quant, performance, microstructure, structure, risk = _empty_context()
    quant["lstm"]["direction"] = 1
    quant["transformer"]["direction"] = 1
    quant["rl_agent"]["action"] = "BUY"
    quant["statistical_model"]["direction"] = 1
    _, verdict = analyst._consensus_fallback(
        quant, performance, microstructure, structure, risk
    )
    assert verdict["model_agreement_count"] == "4/4"
    assert verdict["recommendation"] == "reject"
    assert verdict["reason_code"] == "reason_code_oos_edge_unavailable"


def test_setup_edge_requires_at_least_one_hundred_observations():
    analyst = LLMTradingAnalyst()
    quant, performance, microstructure, structure, risk = _empty_context()
    quant["lstm"]["direction"] = 1
    quant["transformer"]["direction"] = 1
    quant["rl_agent"]["action"] = "BUY"
    quant["statistical_model"]["direction"] = 1
    performance.update({
        "reason_code_trade_count": 99,
        "reason_code_historical_win_rate": 60.0,
        "reason_code_profit_factor": 1.5,
        "reason_code_ev_per_trade": 0.5,
    })
    _, verdict = analyst._consensus_fallback(
        quant, performance, microstructure, structure, risk
    )
    assert verdict["recommendation"] == "reject"
    assert verdict["reason_code"] == "reason_code_oos_edge_unavailable"
