import unittest
from unittest.mock import MagicMock
import os
import sys

# Add project root to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import settings as cfg
from modules.risk_manager import RiskManager

class MockPosition:
    def __init__(self, ticket=1001, symbol="XAUUSD", pos_type=0, price_open=2000.0, price_current=2000.0, sl=1998.0, tp=2005.0, volume=0.10):
        self.ticket = ticket
        self.symbol = symbol
        self.type = pos_type  # 0 for BUY, 1 for SELL
        self.price_open = price_open
        self.price_current = price_current
        self.sl = sl
        self.tp = tp
        self.volume = volume
        self.magic = 999999
        self.pattern_tier = "scalp"

class TestProfitFactorRecovery(unittest.TestCase):
    def setUp(self):
        self.gateway = MagicMock()
        self.gateway.symbols_data = {
            "XAUUSD": {"point": 0.01, "digits": 2, "lot_step": 0.01},
            "EURUSD": {"point": 0.00001, "digits": 5, "lot_step": 0.01}
        }
        self.gateway.modify_sl.return_value = True
        self.gateway.close_partial_position.return_value = MagicMock(retcode=0)
        self.risk_mgr = RiskManager(self.gateway)

    def test_breakeven_requires_1r_minimum(self):
        """Verify break-even does NOT trigger if profit is below 1.0R (initial SL distance)."""
        pos = MockPosition(symbol="XAUUSD", pos_type=0, price_open=2000.0, sl=1998.0, tp=2005.0, volume=0.10)
        # Initial SL distance = (2000 - 1998)/0.01 = 200 points (2.00 Gold move)
        # Set price_current to 2001.0 (100 points gain = 0.5R)
        pos.price_current = 2001.0
        
        self.risk_mgr.check_breakeven(pos)
        
        # Verify SL modification was NOT called because profit < 1.0R
        self.gateway.modify_sl.assert_not_called()
        self.gateway.close_partial_position.assert_not_called()

    def test_breakeven_and_partial_tp_at_1r(self):
        """Verify break-even and partial TP remain disabled even at 1.0R."""
        self.assertFalse(cfg.BREAKEVEN_ENABLED)
        pos = MockPosition(symbol="XAUUSD", pos_type=0, price_open=2000.0,
                           sl=1998.0, tp=2005.0, volume=0.10)
        pos.price_current = 2002.0

        self.risk_mgr.check_breakeven(pos)

        self.gateway.close_partial_position.assert_not_called()
        self.gateway.modify_sl.assert_not_called()


    def test_trailing_stop_remains_disabled_even_after_trigger(self):
        """Verify trailing stop remains disabled when profit exceeds 1.2R."""
        self.assertFalse(cfg.TRAILING_STOP_ENABLED)
        pos = MockPosition(symbol="XAUUSD", pos_type=0, price_open=2000.0,
                           sl=1998.0, tp=2005.0, volume=0.05)
        pos.price_current = 2002.50

        self.risk_mgr.check_trailing_stop(pos)

        self.gateway.modify_sl.assert_not_called()


    def test_atr_scaled_sl_tp_guarantees_2r_minimum(self):
        """Verify atr_scaled_sl_tp enforces minimum 2.0R TP:SL ratio floor."""
        res = self.risk_mgr.atr_scaled_sl_tp("XAUUSD", atr_pts=200.0, confidence=60)
        sl = res["sl_pts"]
        tp = res["tp_pts"]
        rr = res["rr_ratio"]
        
        self.assertGreaterEqual(rr, 2.0, f"R:R ratio {rr} must be >= 2.0R")
        self.assertGreaterEqual(tp, int(sl * 2.0), f"TP ({tp}) must be >= 2.0 * SL ({sl})")

if __name__ == "__main__":
    unittest.main()
