import ast
import importlib.util
import os
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
LEGACY_SCRIPTS = (
    "Aegis_Gold/SIMPLE_BOT.py",
    "Aegis_Gold/TRADE_NOW.py",
    "Aegis_Gold/BOT_FINAL.py",
    "Aegis_Gold/FIXED_BOT.py",
    "Aegis_Gold/BOT_WORKING.py",
    "Aegis_Gold/PRODUCTION_BOT.py",
    "Aegis_Gold/START_FULL_BOT.py",
    "Aegis_Gold/SIMPLE_TRADER.py",
    "mt5_rsi_bot.py",
)


class LegacyExecutionGuardTests(unittest.TestCase):
    def test_every_standalone_legacy_script_refuses_import_by_default(self):
        previous = os.environ.pop("AEGIS_ALLOW_LEGACY_EXECUTION", None)
        try:
            for relative_path in LEGACY_SCRIPTS:
                with self.subTest(script=relative_path):
                    path = REPO_ROOT / relative_path
                    name = "legacy_guard_" + path.stem.lower()
                    spec = importlib.util.spec_from_file_location(name, path)
                    self.assertIsNotNone(spec)
                    self.assertIsNotNone(spec.loader)
                    module = importlib.util.module_from_spec(spec)
                    with self.assertRaises(SystemExit):
                        spec.loader.exec_module(module)
        finally:
            if previous is not None:
                os.environ["AEGIS_ALLOW_LEGACY_EXECUTION"] = previous

    def test_legacy_order_send_calls_require_the_demo_permission_helper(self):
        for relative_path in LEGACY_SCRIPTS:
            source = (REPO_ROOT / relative_path).read_text(encoding="utf-8")
            cursor = 0
            while True:
                send_at = source.find("mt5.order_send(", cursor)
                if send_at < 0:
                    break
                permission_at = source.rfind("_aegis_demo_permission(", 0, send_at)
                self.assertGreaterEqual(
                    permission_at, 0,
                    f"{relative_path} has an order_send without demo account authorization",
                )
                cursor = send_at + 1

    def test_watchdog_emergency_legacy_order_path_has_default_refuse_guard(self):
        path = REPO_ROOT / "Aegis_Gold" / "watchdog.py"
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        function = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "_flatten_all_positions_emergency"
        )
        function_source = ast.get_source_segment(source, function)
        self.assertIn('os.environ.get("AEGIS_ALLOW_LEGACY_EXECUTION") != "1"', function_source)
        self.assertLess(
            function_source.index("AEGIS_ALLOW_LEGACY_EXECUTION"),
            function_source.index("mt5.order_send"),
        )


if __name__ == "__main__":
    unittest.main()
