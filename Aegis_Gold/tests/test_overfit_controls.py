"""Regression tests for chronological ML and calibration safeguards."""

import csv

import numpy as np
import pytest


def test_ml_scaler_is_fitted_only_on_development_partition():
    pytest.importorskip("sklearn")
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import TimeSeriesSplit
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler
    from brain.ml_ensemble import MLEnsemble

    x_train = np.column_stack([np.arange(90, dtype=float), np.arange(90, dtype=float) * 2])
    y_train = np.array([0, 1] * 45)
    weights = np.ones(len(y_train))
    x_test = np.full((30, 2), 10000.0)
    y_test = np.array([0, 1] * 15)
    model = Pipeline([
        ("scaler", StandardScaler()),
        ("model", LogisticRegression(max_iter=200)),
    ])

    MLEnsemble._train_with_cv(
        None, model, x_train, y_train, weights,
        TimeSeriesSplit(n_splits=3), "test", X_test=x_test, y_test=y_test,
    )

    # If the holdout were included in preprocessing, this mean would be huge.
    assert np.allclose(model.named_steps["scaler"].mean_, x_train.mean(axis=0))


def test_xgboost_journal_loader_uses_net_usd_and_chronological_order(tmp_path, monkeypatch):
    from models import retrain as retrain_module

    journal = tmp_path / "journal.csv"
    fields = ["timestamp", "pnl_usd", "pnl_points", "signal_score", "spread_at_entry", "direction", "session"]
    rows = [
        {"timestamp": "2026-02-02T00:00:00+00:00", "pnl_usd": "-2.0", "pnl_points": "99", "signal_score": "70", "spread_at_entry": "20", "direction": "SELL", "session": "LONDON"},
        {"timestamp": "2026-02-01T00:00:00+00:00", "pnl_usd": "1.0", "pnl_points": "-99", "signal_score": "60", "spread_at_entry": "10", "direction": "BUY", "session": "NY"},
    ]
    with journal.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

    monkeypatch.setattr(retrain_module, "JOURNAL_PATH", str(journal))
    features, labels, pnls = retrain_module.load_journal_data()

    assert labels == [1, 0]
    assert pnls == [1.0, -2.0]
    assert features[0][0] == pytest.approx(0.60)
    assert features[0][1] == 1.0


def test_calibration_refuses_to_generate_synthetic_observations(tmp_path, monkeypatch):
    pytest.importorskip("sklearn")
    from brain import train_calibration

    monkeypatch.setattr(train_calibration, "ATTRIBUTION_DB", tmp_path / "missing.db")
    journal = tmp_path / "journal.csv"
    with journal.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["signal_score", "pnl_usd"])
        writer.writeheader()
        for _ in range(25):
            writer.writerow({"signal_score": 75, "pnl_usd": 1.0})
    monkeypatch.setattr(train_calibration, "JOURNAL_CSV", journal)

    confidences, outcomes = train_calibration.load_trade_calibration_data()

    assert len(confidences) == 0
    assert len(outcomes) == 0


def test_ml_minimum_training_size_is_at_least_300():
    from config import settings

    assert settings.ML_MIN_TRAINING_DATA >= 300



def test_calibration_journal_is_sorted_by_utc_timestamp(tmp_path, monkeypatch):
    pytest.importorskip("sklearn")
    from datetime import datetime, timedelta, timezone
    from brain import train_calibration

    monkeypatch.setattr(train_calibration, "ATTRIBUTION_DB", tmp_path / "missing.db")
    monkeypatch.setattr(train_calibration, "MIN_CALIBRATION_TRADES", 200)
    journal = tmp_path / "journal.csv"
    fields = ["timestamp", "signal_score", "pnl_usd"]
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    for i in reversed(range(200)):
        rows.append({
            "timestamp": (start + timedelta(minutes=i)).isoformat(),
            "signal_score": str(50 + (i % 40)),
            "pnl_usd": "1.0" if i % 2 else "-1.0",
        })
    with journal.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    monkeypatch.setattr(train_calibration, "JOURNAL_CSV", journal)

    confidences, outcomes = train_calibration.load_trade_calibration_data()

    assert len(confidences) == 200
    assert confidences[0] == 50.0
    assert confidences[-1] == 89.0
    assert outcomes[0] == 0
    assert outcomes[-1] == 1



def test_risk_eval_blocks_when_daily_trade_limit_reached(monkeypatch):
    from brain import risk_eval

    class Risk:
        def is_daily_loss_limit_reached(self, equity):
            return False
        def daily_trades_ok(self):
            return False

    monkeypatch.setattr(risk_eval.cfg, "SPREAD_LIMITS", {"LONDON": 40})
    result = risk_eval.evaluate_risk({"equity": 1000.0}, None, None, Risk(), "LONDON", 10)
    assert not result.approved
    assert "Daily trade limit" in result.rejection_reason


def test_risk_eval_fails_closed_without_risk_manager():
    from brain.risk_eval import evaluate_risk

    result = evaluate_risk({"equity": 1000.0}, None, None, None, "LONDON", 10)
    assert not result.approved
    assert "Risk manager unavailable" in result.rejection_reason



def test_pattern_news_gate_defaults_to_unavailable():
    from config import settings

    assert settings.NEWS_CALENDAR_DATA_AVAILABLE is False



def test_opposite_direction_bypass_is_absent_from_main_loop():
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "core" / "main.py").read_text(encoding="utf-8")
    assert "opposite_dir_exception" not in source
    assert "OPPOSITE DIRECTION EXCEPTION" not in source



def test_breakeven_and_trailing_are_explicitly_disabled():
    from config import settings
    from modules.risk_manager import RiskManager

    assert settings.BREAKEVEN_ENABLED is False
    assert settings.TRAILING_STOP_ENABLED is False
    # Methods must be callable and report no modification when disabled.
    manager = RiskManager.__new__(RiskManager)
    assert manager.check_breakeven(object()) is False
    assert manager.check_trailing_stop(object()) is False



def test_authorization_fails_closed_when_edge_and_cost_ids_missing():
    from brain.brain import Decision, _attach_authorization

    candidate = Decision(
        action="TRADE", direction="BUY", lot=0.01,
        edge_evidence_id="", cost_model_id="",
        expected_value_usd=None, spread_cost_usd=None,
    )
    result = _attach_authorization(
        candidate, "XAUUSD", [], 10.0, 0.01, None, 0.01,
        session="LONDON", current_equity=1000.0,
    )
    assert result.action == "WAIT"
    assert result.confidence == 0
    assert "AUTHORIZATION_FAILED" in result.reason



def test_journal_mt5_reconciliation_includes_commission_swap_and_fee(tmp_path):
    import importlib.util
    from pathlib import Path
    script = Path(__file__).resolve().parents[1] / "scripts" / "reconcile_journal_mt5.py"
    spec = importlib.util.spec_from_file_location("reconcile_journal_mt5", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    journal = tmp_path / "journal.csv"
    journal.write_text("trade_id,pnl_usd\n123,8.5\n", encoding="utf-8")
    deals = tmp_path / "deals.csv"
    deals.write_text(
        "position_id,profit,commission,swap,fee\n123,10,-1,-0.5,0\n",
        encoding="utf-8",
    )
    assert module.reconcile(journal, deals, module.Decimal("0.01")) == 0



def test_demo_execution_configuration_is_hard_locked():
    from config import settings

    assert settings.DEMO_MODE is True
    assert settings.EXECUTION_ENABLED is False


@pytest.mark.parametrize("route", ["normal", "queued"])
def test_all_gateway_entry_routes_fail_closed_without_news(monkeypatch, caplog, route):
    pytest.importorskip("MetaTrader5", reason="Gateway unit test requires MetaTrader5 import")
    from modules.mt5_gateway import MT5Gateway
    from config import settings as cfg

    monkeypatch.setattr(cfg, "NEWS_CALENDAR_DATA_AVAILABLE", False)
    monkeypatch.setattr(cfg, "BLOCK_ENTRIES_WHEN_NEWS_UNAVAILABLE", True)
    gateway = MT5Gateway.__new__(MT5Gateway)
    gateway._news_blocked_candles = set()

    # Both normal and queued dispatches call the same gateway method.
    result = gateway.execute_order(
        "XAUUSD", "BUY", 0.01, 300, 150, "LONDON",
        candle_time="2026-12-07T10:00:00"
    )
    assert result == (None, 0, 0)
    # Repeated attempt for the same candle remains blocked and logs only once.
    assert gateway.execute_order(
        "XAUUSD", "SELL", 0.01, 300, 150, "LONDON",
        candle_time="2026-12-07T10:00:00"
    ) == (None, 0, 0)
    assert caplog.text.count("ALL ENTRIES BLOCKED: news calendar unavailable") == 1


def test_consecutive_loss_state_exception_rejects_candidate(caplog):
    from brain.risk_eval import evaluate_risk

    class BrokenRisk:
        def is_daily_loss_limit_reached(self, equity):
            return False

        def daily_trades_ok(self):
            return True

        @property
        def consecutive_losses(self):
            raise RuntimeError("trade history read failed")

    result = evaluate_risk(
        {"equity": 1000.0}, None, None, BrokenRisk(), "LONDON", 1.0
    )
    assert result.approved is False
    assert "Consecutive-loss state unavailable" in result.rejection_reason
    assert "Consecutive-loss check failed; rejecting candidate" in caplog.text


def test_cooldown_state_read_error_fails_closed(monkeypatch):
    import builtins
    from modules.risk_manager import RiskManager

    manager = RiskManager.__new__(RiskManager)
    monkeypatch.setattr("modules.risk_manager.os.path.exists", lambda _path: True)

    def denied_open(*args, **kwargs):
        raise OSError("permission denied")

    monkeypatch.setattr(builtins, "open", denied_open)
    assert manager.get_cooldown_left() == float("inf")


@pytest.mark.parametrize("entry_route", ["normal", "queued"])
def test_shared_news_gate_converts_every_dispatch_route_to_wait(monkeypatch, caplog, entry_route):
    from types import SimpleNamespace
    from modules.news_gate import NewsCalendarGate
    from config import settings as cfg

    monkeypatch.setattr(cfg, "NEWS_CALENDAR_DATA_AVAILABLE", False)
    monkeypatch.setattr(cfg, "BLOCK_ENTRIES_WHEN_NEWS_UNAVAILABLE", True)
    gate = NewsCalendarGate()
    decision = SimpleNamespace(
        action="TRADE", confidence=88, news_clear=True,
        reason="candidate", signal_source="PATTERN_ENGINE"
    )
    candle = "2026-12-07T10:00:00"

    assert gate.apply_to_decision(decision, "XAUUSD", candle) is False
    assert decision.action == "WAIT"
    assert decision.confidence == 0
    assert decision.reason.startswith("NEWS_GATE_BLOCKED")
    assert decision.signal_source == "NEWS_GATE"
    assert gate.apply_to_decision(decision, "XAUUSD", candle) is False
    assert caplog.text.count("ALL ENTRIES BLOCKED: news calendar unavailable") == 1


def test_normal_and_queued_core_dispatches_use_shared_news_gate():
    from pathlib import Path

    source = (Path(__file__).parents[1] / "core" / "main.py").read_text(encoding="utf-8")
    assert 'gateway.enforce_news_gate(decision, sym, primary_cand.get("candle_timestamp"))' in source
    assert 'gateway.enforce_news_gate(decision, sym, queued_cand.get("candle_timestamp"))' in source
