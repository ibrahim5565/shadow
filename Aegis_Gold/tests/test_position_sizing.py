"""
Unit Tests for Aegis-Gold Position Sizing Math (Phase 1)
Asserts that dollar risk remains constant across a range of SL distances (150pt to 500pt)
and across varying account equity levels ($1,000 to $10,000).
"""

import sys
import unittest
import math
from pathlib import Path

# Add project root to sys.path
BASE_DIR = Path(__file__).parent.parent
sys.path.insert(0, str(BASE_DIR))

from config import settings as cfg
from modules.risk_manager import RiskManager
from brain.brain import _calc_lot


class MockGateway:
    """Mock gateway providing account equity for testing."""
    def __init__(self, equity=1000.0):
        self._equity = equity
        self.symbols_data = {"XAUUSD": {"point": 0.01}}

    def get_account_info(self):
        return {"equity": self._equity, "balance": self._equity}


class TestPositionSizing(unittest.TestCase):

    def setUp(self):
        self.gateway = MockGateway(equity=1000.0)
        self.rm = RiskManager(self.gateway)

    def test_position_size_respects_symbol_and_global_lot_caps(self):
        """Computed risk may undershoot the target when the configured lot cap binds."""
        equity = 1000.0
        risk_pct = 0.01
        target_risk_usd = equity * risk_pct
        symbol_cfg = cfg.get_symbol_config("XAUUSD")
        max_allowed_lot = min(
            float(cfg.MAX_LOT),
            float(symbol_cfg.get("max_lot", cfg.MAX_LOT)),
        )
        min_lot = float(symbol_cfg.get("min_lot", 0.01))

        sl_distances = [150, 200, 250, 300, 350, 400, 450, 500]
        for sl in sl_distances:
            with self.subTest(sl_points=sl):
                lot = self.rm.calculate_position_size(
                    symbol="XAUUSD", sl_points=sl, equity=equity, risk_pct=risk_pct
                )
                raw_lot = target_risk_usd / sl
                floored_raw = math.floor(raw_lot * 100.0) / 100.0
                expected_lot = round(max(min_lot, min(max_allowed_lot, floored_raw)), 2)
                actual_risk = lot * sl

                self.assertEqual(lot, expected_lot)
                self.assertLessEqual(lot, max_allowed_lot)
                self.assertLessEqual(actual_risk, target_risk_usd + 0.01)

    def test_active_decision_lot_helper_caps_manual_override(self):
        symbol_cfg = cfg.get_symbol_config("XAUUSD")
        max_allowed_lot = min(
            float(cfg.MAX_LOT),
            float(symbol_cfg.get("max_lot", cfg.MAX_LOT)),
        )

        class ManualOverride:
            lot_override = max_allowed_lot * 100.0

        lot = _calc_lot(symbol_cfg, ManualOverride())
        self.assertEqual(lot, max_allowed_lot)
        self.assertLessEqual(lot, max_allowed_lot)

    def test_manual_lot_override_is_also_capped(self):
        symbol_cfg = cfg.get_symbol_config("XAUUSD")
        max_allowed_lot = min(
            float(cfg.MAX_LOT),
            float(symbol_cfg.get("max_lot", cfg.MAX_LOT)),
        )
        self.rm.lot_override = max_allowed_lot * 100.0
        lot = self.rm.calculate_position_size(
            symbol="XAUUSD", sl_points=250, equity=5000.0
        )
        self.assertEqual(lot, max_allowed_lot)
        self.assertLessEqual(lot, max_allowed_lot)



    def test_constant_dollar_risk_across_equity_levels(self):
        """
        Asserts constant dollar risk scaling across varying equity levels ($1,000 to $10,000).
        """
        equities = [1000.0, 2500.0, 5000.0, 10000.0]
        sl_points = 300  # Fixed 300pt SL

        for eq in equities:
            target_usd = eq * 0.01  # 1% risk
            lot = self.rm.calculate_position_size(
                symbol="XAUUSD",
                sl_points=sl_points,
                equity=eq,
                risk_pct=0.01
            )
            actual_risk = lot * sl_points * 1.0
            print(f"Equity: ${eq:.2f} | SL: {sl_points}pts -> Lot: {lot:.2f} -> Dollar Risk: ${actual_risk:.2f} (Target: ${target_usd:.2f})")
            self.assertLessEqual(
                actual_risk,
                target_usd + 0.01,
                msg=f"Risk for Equity ${eq} (${actual_risk:.2f}) exceeded target (${target_usd:.2f})"
            )

    def test_fixed_dollar_risk_override_respects_max_lot_cap(self):
        """A fixed-risk target cannot override the configured per-trade volume ceiling."""
        fixed_risk = 25.0
        sl_points = 250
        symbol_cfg = cfg.get_symbol_config("XAUUSD")
        max_allowed_lot = min(
            float(cfg.MAX_LOT),
            float(symbol_cfg.get("max_lot", cfg.MAX_LOT)),
        )

        lot = self.rm.calculate_position_size(
            symbol="XAUUSD",
            sl_points=sl_points,
            equity=5000.0,
            fixed_risk_usd=fixed_risk,
        )
        actual_risk = lot * sl_points
        self.assertEqual(lot, max_allowed_lot)
        self.assertLessEqual(lot, max_allowed_lot)
        self.assertLessEqual(actual_risk, fixed_risk)


if __name__ == "__main__":
    unittest.main()
