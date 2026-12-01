"""
tests/test_pattern_backtest.py
===============================
AEGIS GOLD — Pattern Backtest Engine Unit Tests

Verifies:
1. PatternBacktestEngine runs chronological pattern replay.
2. Returns structured pattern performance metrics and breakdown by pattern type.
"""

import sys
import os
import unittest
import math
from types import SimpleNamespace
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from backtest.pattern_backtest_engine import PatternBacktestEngine


class TestPatternBacktest(unittest.TestCase):

    def test_pattern_backtest_engine_execution(self):
        """PatternBacktestEngine executes simulation on candle history."""
        engine = PatternBacktestEngine(symbol="XAUUSD", spread_pts=15.0, slippage_pts=10.0)
        t0 = datetime(2024, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
        bars = []
        curr = 2000.0
        trend = 1.0

        for i in range(120):
            if i % 30 == 0:
                trend = -trend
            imp = (20.0 * trend) if (i % 10 in (1, 2)) else (math.sin(i / 2.0) * 1.5)
            o = curr
            c = o + imp
            h = max(o, c) + 2.0
            l = min(o, c) - 2.0
            t = int((t0 + timedelta(minutes=5 * i)).timestamp())
            bars.append({"time": t, "open": o, "high": h, "low": l, "close": c, "volume": 500})
            curr = c

        res = engine.run_pattern_backtest(bars)
        self.assertIn("total_trades", res)
        self.assertIn("win_rate", res)
        self.assertIn("profit_factor", res)
        self.assertIn("pattern_matrix", res)


class TestPatternBacktestProbabilityCalibration(unittest.TestCase):

    def test_uncalibrated_consensus_score_is_not_used_as_win_probability(self):
        engine = PatternBacktestEngine()
        consensus = SimpleNamespace(model_consensus=99.0)
        self.assertIsNone(engine._get_calibrated_win_probability(
            consensus, object(), object(),
            datetime(2026, 1, 1, tzinfo=timezone.utc),
        ))

    def test_calibrated_probability_provider_is_used(self):
        engine = PatternBacktestEngine(
            win_probability_provider=lambda **kwargs: {
                "probability": 0.63,
                "evidence_id": "TEST_ONLY_CALIBRATION",
                "sample_size": 100,
                "is_out_of_sample": True,
                "training_cutoff_time": "2025-12-31T00:00:00+00:00",
            },
            contract_size=100,
        )
        result = engine._get_calibrated_win_probability(
            SimpleNamespace(model_consensus=10.0), object(), object(),
            datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        self.assertEqual(result, (
            0.63, "TEST_ONLY_CALIBRATION", 100, "2025-12-31T00:00:00+00:00"
        ))

    def test_invalid_calibrated_probability_fails_closed(self):
        for invalid in (0.0, 1.0, -0.2, 1.2, float("nan"), float("inf")):
            engine = PatternBacktestEngine(
                win_probability_provider=lambda **kwargs: {
                    "probability": invalid,
                    "evidence_id": "TEST_ONLY_CALIBRATION",
                    "sample_size": 100,
                    "is_out_of_sample": True,
                    "training_cutoff_time": "2025-12-31T00:00:00+00:00",
                },
                contract_size=100,
            )
            self.assertIsNone(engine._get_calibrated_win_probability(
                object(), object(), object(),
                datetime(2026, 1, 1, tzinfo=timezone.utc),
            ))


    def test_probability_provider_must_return_evidence_identifier(self):
        engine = PatternBacktestEngine(
            win_probability_provider=lambda **kwargs: {
                "probability": 0.63, "evidence_id": "TEST_ONLY_CALIBRATION",
                "sample_size": 100, "is_out_of_sample": True,
                "training_cutoff_time": "2025-12-31T00:00:00+00:00",
            },
            contract_size=100,
        )
        self.assertIsNone(engine._get_calibrated_win_probability(
            object(), object(), object(),
            datetime(2026, 1, 1, tzinfo=timezone.utc),
        ))

    def test_invalid_contract_size_is_unavailable(self):
        for value in (None, 0.0, -1.0, float("nan"), float("inf"), "invalid"):
            engine = PatternBacktestEngine(contract_size=value)
            self.assertIsNone(engine.contract_size)


class TestPatternBacktestPriceGeometry(unittest.TestCase):

    def test_buy_requires_stop_below_entry_and_target_above(self):
        self.assertTrue(PatternBacktestEngine._valid_price_geometry("BUY", 100, 99, 102))
        self.assertFalse(PatternBacktestEngine._valid_price_geometry("BUY", 100, 101, 102))
        self.assertFalse(PatternBacktestEngine._valid_price_geometry("BUY", 100, 99, 100))

    def test_sell_requires_target_below_entry_and_stop_above(self):
        self.assertTrue(PatternBacktestEngine._valid_price_geometry("SELL", 100, 102, 98))
        self.assertFalse(PatternBacktestEngine._valid_price_geometry("SELL", 100, 99, 98))
        self.assertFalse(PatternBacktestEngine._valid_price_geometry("SELL", 100, 102, 100))

    def test_invalid_or_nonfinite_levels_rejected(self):
        for direction, entry, stop, target in (
            ("BUY", 100, 99, float("nan")),
            ("SELL", 100, float("inf"), 98),
            ("HOLD", 100, 99, 101),
            ("BUY", -1, -2, 1),
        ):
            self.assertFalse(PatternBacktestEngine._valid_price_geometry(
                direction, entry, stop, target
            ))


    def test_calibration_rejects_insufficient_or_future_training_data(self):
        decision_time = datetime(2026, 1, 1, tzinfo=timezone.utc)
        base = {
            "probability": 0.63,
            "evidence_id": "TEST_ONLY_CALIBRATION",
            "sample_size": 100,
            "is_out_of_sample": True,
            "training_cutoff_time": "2025-12-31T00:00:00+00:00",
        }
        invalid_cases = [
            {**base, "sample_size": 99},
            {**base, "is_out_of_sample": False},
            {**base, "training_cutoff_time": "2026-01-02T00:00:00+00:00"},
        ]
        for evidence in invalid_cases:
            engine = PatternBacktestEngine(
                win_probability_provider=lambda **kwargs: evidence,
                contract_size=100,
            )
            self.assertIsNone(engine._get_calibrated_win_probability(
                object(), object(), object(), decision_time
            ))
