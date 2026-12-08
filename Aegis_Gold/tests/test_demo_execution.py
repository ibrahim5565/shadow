import unittest
from types import SimpleNamespace

from modules.demo_execution import demo_execution_permission


class FakeMT5:
    ACCOUNT_TRADE_MODE_DEMO = 0
    ACCOUNT_TRADE_MODE_REAL = 2

    def __init__(self, trade_mode=0, server="MetaQuotes-Demo"):
        self.account = SimpleNamespace(trade_mode=trade_mode, server=server)

    def account_info(self):
        return self.account


class FakeSettings:
    EXECUTION_ENABLED = True
    DEMO_MODE = True
    MT5_SERVER = "MetaQuotes-Demo"
    DAILY_ORDER_CAP = 10
    MAX_SPREAD_TO_SL_RATIO = 0.20
    STOPOUT_COOLDOWN_SEC = 300
    NEWS_GATE_ENABLED = True

    @staticmethod
    def get_symbol_config(symbol):
        return {"max_lot": 0.01}


class DemoExecutionPermissionTests(unittest.TestCase):
    def test_default_off_environment_refuses(self):
        ok, reason = demo_execution_permission(FakeMT5(), FakeSettings(), "XAUUSD", {})
        self.assertFalse(ok)
        self.assertEqual(reason, "DEMO_EXECUTION_ENV_SWITCH_OFF")

    def test_demo_account_with_matching_server_and_limits_is_eligible(self):
        ok, reason = demo_execution_permission(
            FakeMT5(), FakeSettings(), "XAUUSD", {"AEGIS_DEMO_EXECUTION": "1"}
        )
        self.assertTrue(ok)
        self.assertEqual(reason, "DEMO_EXECUTION_PRECONDITIONS_MET")

    def test_real_account_is_refused(self):
        ok, reason = demo_execution_permission(
            FakeMT5(FakeMT5.ACCOUNT_TRADE_MODE_REAL), FakeSettings(),
            "XAUUSD", {"AEGIS_DEMO_EXECUTION": "1"}
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "MT5_ACCOUNT_NOT_DEMO")

    def test_wrong_server_is_refused(self):
        ok, reason = demo_execution_permission(
            FakeMT5(server="Different-Server"), FakeSettings(),
            "XAUUSD", {"AEGIS_DEMO_EXECUTION": "1"}
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "MT5_SERVER_MISMATCH")

    def test_execution_flag_and_news_gate_are_mandatory(self):
        class DisabledSettings(FakeSettings):
            EXECUTION_ENABLED = False
        ok, reason = demo_execution_permission(
            FakeMT5(), DisabledSettings(), "XAUUSD", {"AEGIS_DEMO_EXECUTION": "1"}
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "PROJECT_EXECUTION_ENABLED_FALSE")

        class NoNewsSettings(FakeSettings):
            NEWS_GATE_ENABLED = False
        ok, reason = demo_execution_permission(
            FakeMT5(), NoNewsSettings(), "XAUUSD", {"AEGIS_DEMO_EXECUTION": "1"}
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "NEWS_GATE_NOT_ENABLED")


if __name__ == "__main__":
    unittest.main()
