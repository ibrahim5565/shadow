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
    def __init__(self):
        self.order_send_calls = 0

    def symbol_info(self, symbol):
        return SimpleNamespace(volume_min=0.01, volume_max=100.0, volume_step=0.01)

    def positions_get(self):
        return []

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


if __name__ == "__main__":
    unittest.main()
