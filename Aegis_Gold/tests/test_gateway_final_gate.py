import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

try:
    import MetaTrader5  # noqa: F401
except ImportError:
    sys.modules["MetaTrader5"] = types.ModuleType("MetaTrader5")

from config import settings as cfg
from modules import mt5_gateway as gateway_module
from modules.mt5_gateway import MT5Gateway
from modules.safety_store import SafetyStore


class FakeMT5:
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1
    ORDER_TIME_GTC = 0
    TRADE_ACTION_DEAL = 1
    TRADE_ACTION_SLTP = 2

    def __init__(self):
        self.order_send_calls = 0
        self.position = SimpleNamespace(
            symbol="XAUUSD", ticket=11, volume=0.01, type=self.ORDER_TYPE_BUY,
            sl=1.0, tp=2.0
        )

    def symbol_info(self, symbol):
        return SimpleNamespace(volume_min=0.01, volume_max=100.0, volume_step=0.01)

    def symbol_info_tick(self, symbol):
        return SimpleNamespace(bid=1.0, ask=1.1)

    def positions_get(self, ticket=None):
        return [self.position] if ticket is not None else []

    def order_send(self, request):
        self.order_send_calls += 1
        raise AssertionError("order_send must not be called while execution is disabled")


class GatewayFinalGateTests(unittest.TestCase):
    def _gateway(self, database_path):
        gateway = object.__new__(MT5Gateway)
        gateway.safety_store = SafetyStore(database_path)
        gateway._entry_guards = {}
        gateway._order_metadata = {}
        gateway.symbols_data = {}
        gateway._error_counts = {}
        gateway._tg_send = None
        return gateway

    def test_final_gateway_gate_blocks_order_send_when_execution_disabled(self):
        self.assertTrue(cfg.DEMO_MODE)
        self.assertFalse(cfg.EXECUTION_ENABLED)
        with tempfile.TemporaryDirectory() as tmp:
            gateway = self._gateway(Path(tmp) / "safety.sqlite3")
            fake_mt5 = FakeMT5()
            with patch.object(gateway_module, "mt5", fake_mt5):
                result, latency, slippage = gateway.execute_order(
                    "XAUUSD", "BUY", 0.01, 100, 50,
                    {"candle_id": 1783080000, "spread_points": 5.0},
                )
            self.assertIsNone(result)
            self.assertEqual(fake_mt5.order_send_calls, 0)

    def test_final_gateway_gate_fails_closed_when_closed_candle_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            gateway = self._gateway(Path(tmp) / "safety.sqlite3")
            fake_mt5 = FakeMT5()
            with patch.object(gateway_module, "mt5", fake_mt5):
                result, _, _ = gateway.execute_order(
                    "XAUUSD", "BUY", 0.01, 100, 50,
                    {"spread_points": 5.0},
                )
            self.assertIsNone(result)
            self.assertEqual(fake_mt5.order_send_calls, 0)

    def test_management_orders_require_demo_account_even_if_execution_flag_is_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            gateway = self._gateway(Path(tmp) / "safety.sqlite3")
            gateway.symbols_data = {"XAUUSD": {"digits": 2, "lot_step": 0.01}}
            gateway._get_filling_mode = lambda symbol: "FOK"
            fake_mt5 = FakeMT5()
            with patch.object(gateway_module.cfg, "EXECUTION_ENABLED", True):
                with patch.object(gateway_module, "mt5", fake_mt5):
                    self.assertIsNone(gateway.close_position(fake_mt5.position))
                    self.assertIsNone(gateway.close_partial_position(fake_mt5.position, 0.005))
                    self.assertFalse(gateway.modify_sl(11, "XAUUSD", 0.9))
                    self.assertFalse(gateway.modify_tp(11, "XAUUSD", 2.1))
            self.assertEqual(fake_mt5.order_send_calls, 0)

    def test_all_gateway_management_orders_obey_execution_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            gateway = self._gateway(Path(tmp) / "safety.sqlite3")
            gateway.symbols_data = {"XAUUSD": {"digits": 2, "lot_step": 0.01}}
            gateway._get_filling_mode = lambda symbol: "FOK"
            fake_mt5 = FakeMT5()
            with patch.object(gateway_module, "mt5", fake_mt5):
                self.assertIsNone(gateway.close_position(fake_mt5.position))
                self.assertIsNone(gateway.close_partial_position(fake_mt5.position, 0.005))
                self.assertFalse(gateway.modify_sl(11, "XAUUSD", 0.9))
                self.assertFalse(gateway.modify_tp(11, "XAUUSD", 2.1))
            self.assertEqual(fake_mt5.order_send_calls, 0)


if __name__ == "__main__":
    unittest.main()
