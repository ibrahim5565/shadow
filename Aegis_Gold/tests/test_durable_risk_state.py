"""Durability and fail-closed tests for daily order reservations and symbol stop-outs."""
import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from config import settings as cfg
from modules.risk_manager import RiskManager


class TestDurableRiskState(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.daily_path = self.root / "daily_order_counter.json"
        self.cooldown_path = self.root / "symbol_stopout_cooldowns.json"
        self.risk = self.make_risk_manager()

    def tearDown(self):
        self.temp_dir.cleanup()

    def make_risk_manager(self):
        manager = RiskManager(gateway=None)
        manager.daily_order_counter_path = str(self.daily_path)
        manager.symbol_stopout_cooldowns_path = str(self.cooldown_path)
        return manager

    def make_tradeable_except_symbol_cooldown(self, manager):
        manager.start_equity = 10000.0
        manager.is_locked = lambda: False
        manager.is_daily_loss_limit_reached = lambda equity: False
        manager.daily_trades_ok = lambda: True
        manager.session_trades_ok = lambda session: True
        manager.get_cooldown_left = lambda: 0.0
        manager.trades_per_minute_ok = lambda: True
        manager.loss_cooldown_ok = lambda: True
        manager.direction_ok = lambda symbol, direction: True
        manager.calculate_current_drawdown = lambda equity: 0.0
        return manager

    def test_daily_reservations_survive_daily_init_and_new_risk_manager(self):
        with patch.object(cfg, "MAX_DAILY_TRADES", 3):
            self.assertTrue(self.risk.reserve_daily_order())
            self.assertTrue(self.risk.reserve_daily_order())

            self.risk.init_daily(10000.0)
            self.assertEqual(self.risk.daily_trades, 2)

            restarted = self.make_risk_manager()
            restarted.init_daily(10000.0)
            self.assertEqual(restarted.daily_trades, 2)
            self.assertTrue(restarted.reserve_daily_order())
            self.assertFalse(restarted.reserve_daily_order())
            self.assertFalse(restarted.daily_trades_ok())

            state = json.loads(self.daily_path.read_text(encoding="utf-8"))
            self.assertEqual(state["reserved_orders"], 3)
            self.assertEqual(state["utc_date"], RiskManager._utc_date_string())

    def test_filled_position_callback_does_not_double_count_the_reservation(self):
        with patch.object(cfg, "MAX_DAILY_TRADES", 3):
            self.assertTrue(self.risk.reserve_daily_order())
            self.risk.on_trade_open(
                session="LONDON", ticket=98765, direction="BUY", symbol="XAUUSD"
            )

        self.assertEqual(self.risk.daily_trades, 1)
        state = json.loads(self.daily_path.read_text(encoding="utf-8"))
        self.assertEqual(state["reserved_orders"], 1)

    def test_concurrent_reservations_are_atomic_across_risk_manager_instances(self):
        attempts = 20
        limit = 5

        def reserve_one(_):
            manager = self.make_risk_manager()
            return manager.reserve_daily_order()

        with patch.object(cfg, "MAX_DAILY_TRADES", limit):
            with concurrent.futures.ThreadPoolExecutor(max_workers=attempts) as pool:
                results = list(pool.map(reserve_one, range(attempts)))

        self.assertEqual(sum(results), limit)
        state = json.loads(self.daily_path.read_text(encoding="utf-8"))
        self.assertEqual(state["reserved_orders"], limit)

    def test_concurrent_process_reservations_are_atomic(self):
        """Independent Python processes share the OS lock and cannot exceed the limit."""
        attempts = 12
        limit = 4
        child_script = (
            "import sys; "
            "from config import settings as cfg; "
            "from modules.risk_manager import RiskManager; "
            "cfg.MAX_DAILY_TRADES = int(sys.argv[2]); "
            "manager = RiskManager(gateway=None); "
            "manager.daily_order_counter_path = sys.argv[1]; "
            "print('RESERVED' if manager.reserve_daily_order() else 'DENIED')"
        )
        env = os.environ.copy()
        env["PYTHONPATH"] = str(PROJECT_ROOT) + (
            os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
        )

        processes = [
            subprocess.Popen(
                [sys.executable, "-c", child_script, str(self.daily_path), str(limit)],
                cwd=str(PROJECT_ROOT),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for _ in range(attempts)
        ]
        outcomes = []
        for process in processes:
            stdout, stderr = process.communicate(timeout=30)
            self.assertEqual(process.returncode, 0, stderr)
            outcomes.append(stdout.strip())

        self.assertEqual(outcomes.count("RESERVED"), limit)
        self.assertEqual(outcomes.count("DENIED"), attempts - limit)
        state = json.loads(self.daily_path.read_text(encoding="utf-8"))
        self.assertEqual(state["reserved_orders"], limit)

    def test_corrupt_daily_counter_fails_closed(self):
        self.daily_path.write_text("{not valid json", encoding="utf-8")

        self.assertFalse(self.risk.daily_trades_ok())
        self.assertFalse(self.risk.reserve_daily_order())
        self.assertEqual(self.risk.daily_trades, -1)

    def test_old_utc_day_resets_but_future_utc_day_fails_closed(self):
        self.daily_path.write_text(
            json.dumps({"version": 1, "utc_date": "2000-01-01", "reserved_orders": 9}),
            encoding="utf-8",
        )
        self.assertTrue(self.risk.daily_trades_ok())
        self.assertEqual(self.risk.daily_trades, 0)

        future = "2999-01-01"
        self.daily_path.write_text(
            json.dumps({"version": 1, "utc_date": future, "reserved_orders": 0}),
            encoding="utf-8",
        )
        self.assertFalse(self.risk.daily_trades_ok())
        self.assertFalse(self.risk.reserve_daily_order())

    def test_stopout_cooldown_persists_per_symbol_and_reloads(self):
        with patch.object(cfg, "COOLDOWN_AFTER_LOSS_SEC", 900):
            self.assertTrue(self.risk.record_symbol_stopout("xauusd", now=1000.0))

        restarted = self.make_risk_manager()
        self.assertEqual(
            restarted.symbol_stopout_cooldown_left("XAUUSD", now=1200.0),
            700.0,
        )
        self.assertEqual(
            restarted.symbol_stopout_cooldown_left("EURUSD", now=1200.0),
            0.0,
        )

    def test_stopout_cooldown_blocks_only_the_stopped_symbol(self):
        with patch.object(cfg, "COOLDOWN_AFTER_LOSS_SEC", 900):
            self.assertTrue(self.risk.record_symbol_stopout("XAUUSD", now=1000.0))

        manager = self.make_tradeable_except_symbol_cooldown(self.make_risk_manager())
        with patch("modules.risk_manager.time.time", return_value=1200.0):
            self.assertFalse(
                manager.can_trade(
                    session="LONDON", symbol="XAUUSD",
                    direction="BUY", current_equity=10000.0,
                )
            )
            self.assertTrue(
                manager.can_trade(
                    session="LONDON", symbol="EURUSD",
                    direction="BUY", current_equity=10000.0,
                )
            )

    def test_unreadable_symbol_cooldown_state_blocks_entries(self):
        self.cooldown_path.write_text("{not valid json", encoding="utf-8")
        manager = self.make_tradeable_except_symbol_cooldown(self.make_risk_manager())

        self.assertIsNone(manager.symbol_stopout_cooldown_left("XAUUSD", now=1200.0))
        self.assertFalse(
            manager.can_trade(
                session="LONDON", symbol="XAUUSD",
                direction="BUY", current_equity=10000.0,
            )
        )

    def test_realized_loss_persists_symbol_stopout(self):
        with patch.object(cfg, "COOLDOWN_AFTER_LOSS_SEC", 600):
            with patch("modules.risk_manager.time.time", return_value=5000.0):
                self.risk.on_trade_close(-12.50, symbol="EURUSD")

        restarted = self.make_risk_manager()
        self.assertEqual(
            restarted.symbol_stopout_cooldown_left("EURUSD", now=5100.0),
            500.0,
        )

    def test_failed_stopout_persistence_creates_a_fail_closed_lock(self):
        from modules import risk_manager as risk_module

        lock_path = self.root / "fail_closed_risk_lock.json"
        with patch.object(risk_module, "LOCKFILE", str(lock_path)):
            with patch("modules.risk_manager._atomic_write_json",
                       side_effect=OSError("simulated cooldown storage failure")):
                self.risk.on_trade_close(-1.0, symbol="XAUUSD")

            self.assertTrue(self.risk.stop_today)
            self.assertTrue(lock_path.exists())
            self.assertTrue(self.risk.is_locked())

    def test_session_refresh_no_longer_resets_the_daily_order_count(self):
        main_source = (
            Path(__file__).resolve().parents[1] / "core" / "main.py"
        ).read_text(encoding="utf-8")
        self.assertNotIn("risk.daily_trades = 0", main_source)

    def test_gateway_reserves_durably_before_order_send(self):
        gateway_source = (
            Path(__file__).resolve().parents[1] / "modules" / "mt5_gateway.py"
        ).read_text(encoding="utf-8")
        main_source = (
            Path(__file__).resolve().parents[1] / "core" / "main.py"
        ).read_text(encoding="utf-8")

        execute_start = gateway_source.index("    def execute_order(")
        execute_end = gateway_source.index("    def pre_execution_check(", execute_start)
        execute_body = gateway_source[execute_start:execute_end]
        self.assertIn("reserve_order()", execute_body)
        self.assertLess(execute_body.index("reserve_order()"), execute_body.index("mt5.order_send(request)"))
        self.assertIn("gateway.set_entry_reservation_callback(_reserve_entry_if_close_state_clear)", main_source)
        self.assertIn("risk.set_pending_close_state_check(pending_close_store.is_clear_for_entry)", main_source)



    def test_pending_close_state_blocks_entries_and_unreadable_state_fails_closed(self):
        manager = self.make_tradeable_except_symbol_cooldown(self.make_risk_manager())
        manager.set_pending_close_state_check(lambda: False)
        self.assertFalse(manager.can_trade(
            session="LONDON", symbol="XAUUSD", direction="BUY",
            current_equity=10000.0,
        ))

        def unreadable_state():
            raise OSError("simulated pending-close read failure")

        manager.set_pending_close_state_check(unreadable_state)
        self.assertFalse(manager.can_trade(
            session="LONDON", symbol="XAUUSD", direction="BUY",
            current_equity=10000.0,
        ))

        manager.set_pending_close_state_check(lambda: True)
        self.assertTrue(manager.can_trade(
            session="LONDON", symbol="XAUUSD", direction="BUY",
            current_equity=10000.0,
        ))

if __name__ == "__main__":
    unittest.main()