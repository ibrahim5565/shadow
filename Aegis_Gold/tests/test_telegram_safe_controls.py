"""Telegram controls must report broker-verified close state and stop persistence."""
import ast
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from modules.telegram_bot import TelegramBot


class TestTelegramSafeControls(unittest.TestCase):
    def setUp(self):
        self.bot = TelegramBot.__new__(TelegramBot)
        self.messages = []
        self.bot.send = self.messages.append
        self.bot.on_resume = lambda: True
        self.bot.on_close_all = lambda: {
            "requested": 2,
            "accepted": 0,
            "not_accepted": 2,
            "broker_state": "still_open",
            "remaining": 2,
            "pre_query_ok": True,
            "post_query_ok": True,
        }
        self.stopped = []
        self.bot.on_stop_today = self._save_stop_today
        self.paused = []
        self.bot.on_pause = lambda: self.paused.append(True)

    def _save_stop_today(self):
        self.stopped.append(True)
        return True

    def test_resume_does_not_claim_order_execution_enabled(self):
        self.bot._cmd_start_bot([])
        self.assertIn("HARD-DISABLED", self.messages[-1])
        self.assertNotIn("Trading ENABLED", self.messages[-1])

    def test_resume_reports_blocked_when_risk_manager_refuses(self):
        self.bot.on_resume = lambda: False
        self.bot._cmd_start_bot([])
        self.assertIn("Resume was not confirmed", self.messages[-1])
        self.assertIn("HARD-DISABLED", self.messages[-1])

    def test_close_all_reports_broker_state_and_stop_persistence(self):
        self.bot._cmd_close_all([])
        self.assertIn("Broker verification: STILL OPEN", self.messages[-1])
        self.assertIn("0/2", self.messages[-1])
        self.assertIn("Stop-today lock: SAVED", self.messages[-1])
        self.assertEqual(len(self.stopped), 1)
        self.assertNotIn("All positions closed", self.messages[-1])

    def test_closed_broker_state_is_reported_as_closed(self):
        self.bot.on_close_all = lambda: {
            "requested": 2,
            "accepted": 2,
            "not_accepted": 0,
            "broker_state": "closed",
            "remaining": 0,
            "pre_query_ok": True,
            "post_query_ok": True,
        }
        self.bot._cmd_close_all([])
        self.assertIn("Broker verification: CLOSED", self.messages[-1])
        self.assertIn("2/2", self.messages[-1])
        self.assertIn("Stop-today lock: SAVED", self.messages[-1])

    def test_kill_switch_reports_stop_and_broker_state(self):
        self.bot._cmd_kill_switch([])
        self.assertIn("Broker verification: STILL OPEN", self.messages[-1])
        self.assertIn("Stop-today lock: SAVED", self.messages[-1])
        self.assertEqual(len(self.stopped), 1)
        self.assertNotIn("All positions closed", self.messages[-1])

    def test_emergency_close_reports_stop_and_broker_state(self):
        self.bot._cmd_emergencyclose([])
        self.assertIn("Broker verification: STILL OPEN", self.messages[-1])
        self.assertIn("Stop-today lock: SAVED", self.messages[-1])
        self.assertEqual(len(self.stopped), 1)

    def test_kill_never_claims_closed_without_broker_confirmation(self):
        self.bot._cmd_kill([])
        self.assertIn("Broker verification: STILL OPEN", self.messages[-1])
        self.assertIn("Stop-today lock: SAVED", self.messages[-1])
        self.assertIn("Strategy-loop pause: APPLIED", self.messages[-1])
        self.assertEqual(len(self.stopped), 1)
        self.assertNotIn("All open positions closed", self.messages[-1])

    def test_failed_broker_query_is_reported_as_unknown(self):
        self.bot.on_close_all = lambda: {
            "requested": 1,
            "accepted": 1,
            "not_accepted": 0,
            "broker_state": "unknown",
            "remaining": None,
            "pre_query_ok": True,
            "post_query_ok": False,
        }
        self.bot._cmd_kill_switch([])
        self.assertIn("Broker verification: UNKNOWN", self.messages[-1])
        self.assertNotIn("Broker verification: CLOSED", self.messages[-1])

    def test_stop_today_false_is_reported_as_not_saved(self):
        self.bot.on_stop_today = lambda: False
        self.bot._cmd_emergencyclose([])
        self.assertIn("Stop-today lock: NOT SAVED", self.messages[-1])

    def test_missing_or_unstructured_close_result_is_unknown(self):
        self.bot.on_close_all = lambda: {"requested": 0, "accepted": 0, "not_accepted": 0}
        self.bot._cmd_close_all([])
        self.assertIn("Broker verification: UNKNOWN", self.messages[-1])

    def test_restart_is_manual_and_does_not_exit_process(self):
        self.bot._cmd_restart([])
        self.assertIn("Automatic restart is disabled", self.messages[-1])


    def test_telegram_http_calls_keep_certificate_verification_enabled(self):
        source_path = PROJECT_ROOT / "modules" / "telegram_bot.py"
        source = source_path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for keyword in node.keywords:
                self.assertFalse(
                    keyword.arg == "verify" and isinstance(keyword.value, ast.Constant)
                    and keyword.value.value is False,
                    "Telegram HTTP call must not disable TLS certificate verification",
                )
        self.assertNotIn("urllib3.disable_warnings", source)
        self.assertNotIn("InsecureRequestWarning", source)


if __name__ == "__main__":
    unittest.main()
