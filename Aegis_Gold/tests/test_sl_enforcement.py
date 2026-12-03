"""
Unit Test: Mandatory Broker-Side Hard SL Enforcement
=====================================================
Verifies that MT5Gateway.build_order_request() and execute_order()
NEVER produce an MT5 order request payload with sl = 0.0, even when
sl_pts <= 0 is passed.
"""

import math
import sys
import types
import unittest
from unittest.mock import patch
from pathlib import Path

BASE_DIR = Path(__file__).parent.parent
sys.path.insert(0, str(BASE_DIR))

# The request-builder tests do not connect to MT5. Provide only the constants
# and read-only symbol lookup needed when the MetaTrader5 package is absent
# (for example, on the Linux CI runner).
try:
    import MetaTrader5  # noqa: F401
except ImportError:
    mt5_stub = types.ModuleType("MetaTrader5")
    mt5_stub.TRADE_ACTION_DEAL = 1
    mt5_stub.ORDER_TYPE_BUY = 0
    mt5_stub.ORDER_TYPE_SELL = 1
    mt5_stub.ORDER_FILLING_FOK = 0
    mt5_stub.ORDER_TIME_GTC = 0
    mt5_stub.TRADE_RETCODE_DONE = 10009
    mt5_stub.TRADE_RETCODE_DONE_PARTIAL = 10010
    mt5_stub.symbol_info = lambda _symbol: None
    sys.modules["MetaTrader5"] = mt5_stub

from modules import mt5_gateway as gateway_module
from modules.mt5_gateway import MT5Gateway


class TestSLEnforcement(unittest.TestCase):

    def setUp(self):
        self.gateway = MT5Gateway()
        # Mock symbol data for test
        self.gateway.symbols_data = {
            "XAUUSD": {"point": 0.01, "digits": 2},
            "EURUSD": {"point": 0.00001, "digits": 5}
        }

    def test_xauusd_sl_zero_is_floored(self):
        """Passing sl_pts=0 for XAUUSD must floor SL to 150 points ($1.50)."""
        req = self.gateway.build_order_request(
            symbol="XAUUSD", direction="BUY", lot=0.01, tp_pts=350, sl_pts=0, price=2000.00, type_filling=1
        )
        self.assertNotEqual(req["sl"], 0.0, "SL must not be 0.0")
        self.assertEqual(req["sl"], 1998.50, "BUY SL at 2000.00 with 150pt floor should be 1998.50")

    def test_eurusd_sl_zero_is_floored(self):
        """Passing sl_pts=0 for EURUSD must floor SL to 40 points."""
        req = self.gateway.build_order_request(
            symbol="EURUSD", direction="BUY", lot=0.01, tp_pts=80, sl_pts=0, price=1.10000, type_filling=1
        )
        self.assertNotEqual(req["sl"], 0.0, "SL must not be 0.0")
        self.assertEqual(req["sl"], 1.09960, "BUY SL at 1.10000 with 40pt floor should be 1.09960")

    def test_sell_order_sl_floored(self):
        """SELL order with sl_pts=0 must add SL above entry price."""
        req = self.gateway.build_order_request(
            symbol="XAUUSD", direction="SELL", lot=0.01, tp_pts=350, sl_pts=0, price=2000.00, type_filling=1
        )
        self.assertNotEqual(req["sl"], 0.0, "SELL SL must not be 0.0")
        self.assertEqual(req["type"], gateway_module.mt5.ORDER_TYPE_SELL)
        self.assertEqual(req["sl"], 2001.50, "SELL SL at 2000.00 with 150pt floor should be 2001.50")
        self.assertEqual(req["tp"], 1996.50, "SELL TP must be below the 2000.00 entry")

    def test_valid_sl_pts_preserved(self):
        """Explicit valid sl_pts (e.g. 200pts) should be preserved."""
        req = self.gateway.build_order_request(
            symbol="XAUUSD", direction="BUY", lot=0.01, tp_pts=400, sl_pts=200, price=2000.00, type_filling=1
        )
        self.assertEqual(req["sl"], 1998.00, "BUY SL with 200pt SL should be 1998.00")

    def test_verify_sl_enforcement_method(self):
        """Runtime self-check method must return True."""
        res = self.gateway.verify_sl_enforcement()
        self.assertTrue(res, "verify_sl_enforcement() must return True")

    def test_lot_below_broker_minimum_is_rejected_not_raised(self):
        # If the broker minimum is 0.01, a risk-sized 0.005 request must be
        # rejected rather than silently increased to 0.01.
        with patch.object(gateway_module.mt5, "symbol_info", return_value=None, create=True):
            with self.assertRaisesRegex(ValueError, "below broker minimum"):
                self.gateway.normalize_volume("XAUUSD", 0.005)

    def test_nan_lot_is_rejected(self):
        with self.assertRaises(ValueError):
            self.gateway.build_order_request(
                "XAUUSD", "BUY", math.nan, 350, 150, 2000.0, type_filling=1
            )

    def test_infinite_lot_is_rejected(self):
        with self.assertRaises(ValueError):
            self.gateway.build_order_request(
                "XAUUSD", "BUY", math.inf, 350, 150, 2000.0, type_filling=1
            )

    def test_nonfinite_entry_price_is_rejected(self):
        with self.assertRaises(ValueError):
            self.gateway.build_order_request(
                "XAUUSD", "BUY", 0.01, 350, 150, math.nan, type_filling=1
            )

    def test_nonfinite_symbol_point_is_rejected(self):
        self.gateway.symbols_data["XAUUSD"]["point"] = math.nan
        with self.assertRaises(ValueError):
            self.gateway.build_order_request(
                "XAUUSD", "BUY", 0.01, 350, 150, 2000.0, type_filling=1
            )

    def test_nonfinite_sl_points_are_rejected(self):
        with self.assertRaises(ValueError):
            self.gateway.build_order_request(
                "XAUUSD", "BUY", 0.01, 350, math.nan, 2000.0, type_filling=1
            )

    def test_nonfinite_tp_points_are_rejected(self):
        with self.assertRaises(ValueError):
            self.gateway.build_order_request(
                "XAUUSD", "BUY", 0.01, math.nan, 150, 2000.0, type_filling=1
            )

    def test_invalid_direction_is_rejected(self):
        with self.assertRaises(ValueError):
            self.gateway.build_order_request(
                "XAUUSD", "HOLD", 0.01, 350, 150, 2000.0, type_filling=1
            )

    def test_full_and_partial_fills_are_both_tracked_as_accepted(self):
        done = getattr(gateway_module.mt5, "TRADE_RETCODE_DONE", 10009)
        partial = getattr(gateway_module.mt5, "TRADE_RETCODE_DONE_PARTIAL", 10010)
        self.assertTrue(self.gateway._order_result_accepted(types.SimpleNamespace(retcode=done)))
        self.assertTrue(self.gateway._order_result_accepted(types.SimpleNamespace(retcode=partial)))
        self.assertFalse(self.gateway._order_result_accepted(types.SimpleNamespace(retcode=10006)))
        self.assertFalse(self.gateway._order_result_accepted(None))

    def test_gateway_rejects_positions_not_owned_by_aegis(self):
        magic = gateway_module.cfg.MAGIC_NUMBER
        self.assertTrue(self.gateway._owns_position(types.SimpleNamespace(ticket=1, magic=magic)))
        self.assertFalse(self.gateway._owns_position(types.SimpleNamespace(ticket=2, magic=magic + 1)))
        self.assertFalse(self.gateway._owns_position(types.SimpleNamespace(ticket=3)))

    def test_partial_close_volume_is_floored_without_rounding_up(self):
        self.assertEqual(self.gateway._normalize_close_volume(0.015, 0.10, 0.01), 0.01)
        self.assertEqual(self.gateway._normalize_close_volume(0.02, 0.015, 0.01), 0.01)

    def test_partial_close_volume_below_broker_step_is_rejected(self):
        with self.assertRaises(ValueError):
            self.gateway._normalize_close_volume(0.005, 0.10, 0.01)

    def test_partial_close_rejects_nonfinite_volume(self):
        with self.assertRaises(ValueError):
            self.gateway._normalize_close_volume(math.nan, 0.10, 0.01)

    def _mock_position(self, direction, sl):
        return types.SimpleNamespace(
            ticket=123,
            magic=gateway_module.cfg.MAGIC_NUMBER,
            symbol="XAUUSD",
            type=direction,
            sl=sl,
            tp=2010.0,
        )

    def test_modify_sl_rejects_symbol_mismatch(self):
        position = self._mock_position(gateway_module.mt5.ORDER_TYPE_BUY, 1998.0)
        with patch.object(gateway_module.mt5, "positions_get", return_value=[position], create=True):
            self.assertFalse(self.gateway.modify_sl(123, "EURUSD", 1999.0))

    def test_modify_sl_rejects_nonfinite_price(self):
        position = self._mock_position(gateway_module.mt5.ORDER_TYPE_BUY, 1998.0)
        with patch.object(gateway_module.mt5, "positions_get", return_value=[position], create=True):
            self.assertFalse(self.gateway.modify_sl(123, "XAUUSD", math.nan))

    def test_modify_sl_cannot_widen_existing_buy_stop(self):
        position = self._mock_position(gateway_module.mt5.ORDER_TYPE_BUY, 1998.0)
        with patch.object(gateway_module.mt5, "positions_get", return_value=[position], create=True):
            self.assertFalse(self.gateway.modify_sl(123, "XAUUSD", 1997.0))

    def test_modify_sl_cannot_widen_existing_sell_stop(self):
        position = self._mock_position(gateway_module.mt5.ORDER_TYPE_SELL, 2002.0)
        with patch.object(gateway_module.mt5, "positions_get", return_value=[position], create=True):
            self.assertFalse(self.gateway.modify_sl(123, "XAUUSD", 2003.0))

    def test_modify_tp_rejects_symbol_mismatch_and_nonfinite_price(self):
        position = self._mock_position(gateway_module.mt5.ORDER_TYPE_BUY, 1998.0)
        with patch.object(gateway_module.mt5, "positions_get", return_value=[position], create=True):
            self.assertFalse(self.gateway.modify_tp(123, "EURUSD", 2020.0))
            self.assertFalse(self.gateway.modify_tp(123, "XAUUSD", math.inf))


if __name__ == "__main__":
    unittest.main()
