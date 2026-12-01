"""Telegram controls must not overstate execution or position-close state."""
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
        }
        self.stopped = []
        self.bot.on_stop_today = lambda: self.stopped.append(True)

    def test_resume_does_not_claim_order_execution_enabled(self):
        self.bot._cmd_start_bot([])
        self.assertIn("HARD-DISABLED", self.messages[-1])
        self.assertNotIn("Trading ENABLED", self.messages[-1])

    def test_resume_reports_blocked_when_risk_manager_refuses(self):
        self.bot.on_resume = lambda: False
        self.bot._cmd_start_bot([])
        self.assertIn("Resume was not confirmed", self.messages[-1])
        self.assertIn("HARD-DISABLED", self.messages[-1])

    def test_close_all_reports_acceptance_not_confirmed_closure(self):
        self.bot._cmd_close_all([])
        self.assertIn("0/2", self.messages[-1])
        self.assertIn("verify remaining positions in MT5", self.messages[-1])
        self.assertNotIn("All positions closed", self.messages[-1])

    def test_kill_switch_reports_stop_and_failed_close_requests(self):
        self.bot._cmd_kill_switch([])
        self.assertTrue(self.stopped)
        self.assertIn("stopped for today", self.messages[-1])
        self.assertIn("0/2", self.messages[-1])
        self.assertNotIn("All positions closed", self.messages[-1])

    def test_emergency_close_does_not_claim_every_position_closed(self):
        self.bot._cmd_emergencyclose([])
        self.assertTrue(self.stopped)
        self.assertIn("0/2", self.messages[-1])
        self.assertIn("verify remaining positions in MT5", self.messages[-1])

    def test_restart_is_manual_and_does_not_exit_process(self):
        self.bot._cmd_restart([])
        self.assertIn("Automatic restart is disabled", self.messages[-1])


if __name__ == "__main__":
    unittest.main()
