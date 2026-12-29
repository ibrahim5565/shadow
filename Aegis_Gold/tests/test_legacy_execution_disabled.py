"""Safety tests for retired scripts and the MT5 execution gateway."""
import ast
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import unittest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = PROJECT_ROOT.parent
LEGACY_DIRECT_EXECUTION_FILES = (
    PROJECT_ROOT / "archive" / "BOT_FINAL.py",
    PROJECT_ROOT / "archive" / "BOT_WORKING.py",
    PROJECT_ROOT / "archive" / "FIXED_BOT.py",
    PROJECT_ROOT / "archive" / "PRODUCTION_BOT.py",
    PROJECT_ROOT / "archive" / "RUN_BOT.py",
    PROJECT_ROOT / "archive" / "SIMPLE_BOT.py",
    PROJECT_ROOT / "archive" / "SIMPLE_TRADER.py",
    PROJECT_ROOT / "archive" / "SINGLE_CLEAN_BOT.py",
    PROJECT_ROOT / "archive" / "START_FULL_BOT.py",
    PROJECT_ROOT / "archive" / "TRADE_NOW.py",
    PROJECT_ROOT / "archive" / "auto_restart_bot.py",
    PROJECT_ROOT / "archive" / "start_bot.py",
    REPOSITORY_ROOT / "mt5_rsi_bot.py",
)


class TestLegacyExecutionDisabled(unittest.TestCase):
    def test_legacy_scripts_are_inert_and_contain_no_order_dispatch(self):
        for path in LEGACY_DIRECT_EXECUTION_FILES:
            with self.subTest(path=str(path)):
                source = path.read_text(encoding="utf-8")
                self.assertIn("raise SystemExit", source)
                self.assertIn("disabled", source.lower())
                self.assertNotIn("order_send", source)

    def test_gateway_send_paths_check_execution_permission_first(self):
        gateway_path = PROJECT_ROOT / "modules" / "mt5_gateway.py"
        tree = ast.parse(gateway_path.read_text(encoding="utf-8"))
        _attach_parents(tree)
        send_calls = []

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (isinstance(func, ast.Attribute) and func.attr == "order_send"):
                continue

            owner = node
            while owner is not None and not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                owner = getattr(owner, "_parent", None)
            self.assertIsNotNone(owner, "order_send must be inside a gateway method")

            permission_lines = [
                child.lineno
                for child in ast.walk(owner)
                if isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr == "_execution_permitted"
            ]
            self.assertTrue(permission_lines, f"{owner.name} has no execution permission check")
            self.assertLess(min(permission_lines), node.lineno,
                            f"{owner.name} checks execution permission after order_send")
            send_calls.append((owner.name, node.lineno))

        self.assertEqual(len(send_calls), 5, f"Unexpected MT5 send paths: {send_calls}")

    def test_mt5_order_send_is_centralized_in_gateway_only(self):
        gateway_path = PROJECT_ROOT / "modules" / "mt5_gateway.py"
        unexpected = []
        for path in PROJECT_ROOT.rglob("*.py"):
            if path == gateway_path or {"tests", "scratch"}.intersection(path.parts):
                continue
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except (SyntaxError, UnicodeDecodeError):
                continue
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "order_send"
                ):
                    unexpected.append(f"{path.relative_to(PROJECT_ROOT)}:{node.lineno}")
        self.assertEqual(unexpected, [], f"Direct MT5 order_send calls outside gateway: {unexpected}")

    def test_close_all_uses_post_request_broker_snapshot(self):
        sys.path.insert(0, str(PROJECT_ROOT))
        try:
            from config import settings as cfg
            from modules import mt5_gateway as gateway_module
        except (ImportError, ModuleNotFoundError) as exc:
            self.skipTest(f"MetaTrader5 gateway dependency unavailable: {exc}")

        gateway = gateway_module.MT5Gateway.__new__(gateway_module.MT5Gateway)
        gateway._alert = lambda message: None
        position = SimpleNamespace(
            magic=cfg.MAGIC_NUMBER, ticket=123, symbol="XAUUSD",
            volume=0.01, type=0,
        )
        events = []

        def positions_get():
            events.append("query")
            return (position,) if events.count("query") == 1 else ()

        with patch.object(gateway_module.mt5, "positions_get", create=True, side_effect=positions_get):
            with patch.object(
                gateway, "close_position",
                side_effect=lambda pos: (events.append("close") or object()),
            ) as close_request:
                result = gateway.close_all_positions()

        self.assertEqual(events, ["query", "close", "query"])
        self.assertEqual(close_request.call_count, 1)
        self.assertEqual(result["broker_state"], "closed")
        self.assertTrue(result["pre_query_ok"])
        self.assertTrue(result["post_query_ok"])
        self.assertEqual(result["remaining"], 0)

    def test_close_all_reports_still_open_when_broker_snapshot_has_positions(self):
        sys.path.insert(0, str(PROJECT_ROOT))
        try:
            from config import settings as cfg
            from modules import mt5_gateway as gateway_module
        except (ImportError, ModuleNotFoundError) as exc:
            self.skipTest(f"MetaTrader5 gateway dependency unavailable: {exc}")

        gateway = gateway_module.MT5Gateway.__new__(gateway_module.MT5Gateway)
        gateway._alert = lambda message: None
        position = SimpleNamespace(
            magic=cfg.MAGIC_NUMBER, ticket=124, symbol="XAUUSD",
            volume=0.01, type=0,
        )
        with patch.object(gateway_module.mt5, "positions_get", create=True, side_effect=[(position,), (position,)]):
            with patch.object(gateway, "close_position", return_value=object()):
                result = gateway.close_all_positions()

        self.assertEqual(result["broker_state"], "still_open")
        self.assertTrue(result["post_query_ok"])
        self.assertEqual(result["remaining"], 1)

    def test_close_all_never_reports_closed_when_an_initial_query_fails(self):
        sys.path.insert(0, str(PROJECT_ROOT))
        try:
            from modules import mt5_gateway as gateway_module
        except (ImportError, ModuleNotFoundError) as exc:
            self.skipTest(f"MetaTrader5 gateway dependency unavailable: {exc}")

        gateway = gateway_module.MT5Gateway.__new__(gateway_module.MT5Gateway)
        gateway._alert = lambda message: None
        with patch.object(gateway_module.mt5, "positions_get", create=True, side_effect=[None, ()]):
            with patch.object(gateway, "close_position") as close_request:
                result = gateway.close_all_positions()

        close_request.assert_not_called()
        self.assertEqual(result["broker_state"], "unknown")
        self.assertFalse(result["pre_query_ok"])

    def test_close_all_reports_unknown_when_post_request_query_fails(self):
        sys.path.insert(0, str(PROJECT_ROOT))
        try:
            from config import settings as cfg
            from modules import mt5_gateway as gateway_module
        except (ImportError, ModuleNotFoundError) as exc:
            self.skipTest(f"MetaTrader5 gateway dependency unavailable: {exc}")

        gateway = gateway_module.MT5Gateway.__new__(gateway_module.MT5Gateway)
        gateway._alert = lambda message: None
        position = SimpleNamespace(
            magic=cfg.MAGIC_NUMBER, ticket=125, symbol="XAUUSD",
            volume=0.01, type=0,
        )
        with patch.object(gateway_module.mt5, "positions_get", create=True, side_effect=[(position,), None]):
            with patch.object(gateway, "close_position", return_value=object()):
                result = gateway.close_all_positions()

        self.assertEqual(result["broker_state"], "unknown")
        self.assertTrue(result["pre_query_ok"])
        self.assertFalse(result["post_query_ok"])

    def test_never_pause_runner_and_json_artifacts_are_removed(self):
        self.assertFalse((PROJECT_ROOT / "CONTINUE_TRAINING.py").exists())
        self.assertFalse((PROJECT_ROOT / "ABSOLUTE_NEVER_PAUSE_SUMMARY.json").exists())
        self.assertFalse((REPOSITORY_ROOT / "data" / "ABSOLUTE_NEVER_PAUSE.json").exists())
        start_source = (PROJECT_ROOT / "start_aegis.py").read_text(encoding="utf-8")
        self.assertNotIn("CONTINUE_TRAINING.py", start_source)

    def test_naked_position_monitor_cannot_bypass_gateway(self):
        monitor = (PROJECT_ROOT / "brain" / "naked_position_monitor.py").read_text(encoding="utf-8")
        main = (PROJECT_ROOT / "core" / "main.py").read_text(encoding="utf-8")
        self.assertNotIn("order_send", monitor)
        self.assertNotIn("mt5.positions_get(", monitor)
        self.assertIn("gateway.get_open_positions()", monitor)
        self.assertIn("gateway.modify_sl(", monitor)
        self.assertIn("gateway.close_position(", monitor)
        self.assertIn("check_and_protect_open_positions(gateway, telegram)", main)

    def test_legacy_telegram_controller_cannot_override_stop_commands(self):
        from brain.telegram_controller import AdvancedTelegramController
        controller = AdvancedTelegramController()
        self.assertFalse(controller.start_monitoring())
        self.assertIn("BLOCKED", controller.cmd_never_pause())
        self.assertIn("Automatic restart is disabled", controller.cmd_restart())
        self.assertFalse(controller.get_system_status()["execution_enabled"])

    def test_legacy_archive_mover_is_inert(self):
        mover = (PROJECT_ROOT / "scratch" / "archive_legacy_bots.py").read_text(encoding="utf-8")
        self.assertIn("raise SystemExit", mover)
        self.assertNotIn("shutil.move", mover)
        self.assertNotIn("subprocess", mover)

    def test_legacy_watchdog_cannot_launch_or_restart_processes(self):
        watchdog = (PROJECT_ROOT / "watchdog.py").read_text(encoding="utf-8")
        self.assertIn("raise SystemExit", watchdog)
        self.assertNotIn("subprocess.Popen", watchdog)
        self.assertNotIn("restart_mt5", watchdog)

    def test_legacy_windows_launchers_cannot_start_watchdog_or_kill_global_python(self):
        disabled_files = (
            REPOSITORY_ROOT / "BOT_MANAGER.bat",
            REPOSITORY_ROOT / "STOP_BOT_GRACEFUL.bat",
            REPOSITORY_ROOT / "run_aegis.bat",
            REPOSITORY_ROOT / "START_BOT_SILENT.vbs",
            PROJECT_ROOT / "persistence" / "kill_aegis.bat",
            PROJECT_ROOT / "persistence" / "start_persistent.bat",
            PROJECT_ROOT / "persistence" / "master_runner.bat",
            PROJECT_ROOT / "KILL_ALL_PYTHON.bat",
            PROJECT_ROOT / "INSTALL_AUTOSTART.bat",
            PROJECT_ROOT / "START_BOT_NOW.bat",
            PROJECT_ROOT / "START_CLEAN.bat",
            PROJECT_ROOT / "START_SCALP_PRIORITY.bat",
            PROJECT_ROOT / "create_shortcut.vbs",
        )
        for path in disabled_files:
            with self.subTest(path=str(path)):
                source = path.read_text(encoding="utf-8")
                self.assertIn("BLOCKED", source)
                self.assertNotIn("watchdog.py", source.lower())
                self.assertNotIn("taskkill /im python.exe", source.lower())
                self.assertNotIn("subprocess.Popen", source)

    def test_approved_windows_launchers_are_one_shot_and_do_not_clear_locks(self):
        launchers = (
            PROJECT_ROOT / "START_AEGIS.bat",
            PROJECT_ROOT / "start_bot.bat",
            PROJECT_ROOT / "persistence" / "start_aegis.bat",
        )
        for path in launchers:
            with self.subTest(path=str(path)):
                source = path.read_text(encoding="utf-8").lower()
                self.assertIn("start_aegis.py", source)
                self.assertNotIn("watchdog.py", source)
                self.assertNotIn("del /f", source)
                self.assertNotIn("taskkill", source)

    def test_windows_emergency_stop_is_scoped_to_aegis_processes(self):
        stop_script = (PROJECT_ROOT / "STOP_AEGIS.bat").read_text(encoding="utf-8")
        start_script = (PROJECT_ROOT / "start_bot.bat").read_text(encoding="utf-8")
        restart_script = (PROJECT_ROOT / "restart_bot.bat").read_text(encoding="utf-8")
        self.assertIn("IndexOf($root", stop_script)
        self.assertIn("-and", stop_script)
        self.assertNotIn("-or $_.CommandLine -match", stop_script)
        self.assertNotIn("taskkill /im python.exe", stop_script.lower())
        self.assertNotIn("del /f", stop_script.lower())
        self.assertIn('set "PYTHON_EXE=python"', start_script)
        self.assertIn('"%PYTHON_EXE%" "%~dp0start_aegis.py"', start_script)
        self.assertIn('set "PYTHON_EXE=python"', restart_script)
        self.assertIn('"%PYTHON_EXE%" "%~dp0start_aegis.py"', restart_script)

    def test_telegram_stop_today_uses_persistent_risk_lock(self):
        main_source = (PROJECT_ROOT / "core" / "main.py").read_text(encoding="utf-8")
        self.assertIn("telegram.on_stop_today = risk.manual_stop_today", main_source)
        self.assertNotIn("telegram.on_stop_today = lambda: setattr(risk, 'stop_today', True)", main_source)

    def test_self_diagnosis_does_not_exit_or_claim_watchdog_restart(self):
        main_source = (PROJECT_ROOT / "core" / "main.py").read_text(encoding="utf-8")
        tree = ast.parse(main_source)
        function = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "run_self_diagnosis"
        )
        exits = [
            node for node in ast.walk(function)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "sys"
            and node.func.attr == "exit"
        ]
        self.assertEqual(exits, [])
        self.assertNotIn("Restarting process via Watchdog", main_source)
        self.assertNotIn("Turn AlgoTrading ON", main_source)

    def test_execution_is_hard_disabled_in_project_settings(self):
        settings = (PROJECT_ROOT / "config" / "settings.py").read_text(encoding="utf-8")
        self.assertIn("EXECUTION_ENABLED = False", settings)


def _attach_parents(node):
    for child in ast.iter_child_nodes(node):
        child._parent = node
        _attach_parents(child)


if __name__ == "__main__":
    tree = ast.parse((PROJECT_ROOT / "modules" / "mt5_gateway.py").read_text(encoding="utf-8"))
    _attach_parents(tree)
    unittest.main()
