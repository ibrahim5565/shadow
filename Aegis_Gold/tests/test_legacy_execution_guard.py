import ast
import importlib.util
import os
from pathlib import Path

import pytest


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


@pytest.mark.parametrize("relative_path", LEGACY_SCRIPTS)
def test_standalone_legacy_script_import_refuses_by_default(monkeypatch, relative_path):
    monkeypatch.delenv("AEGIS_ALLOW_LEGACY_EXECUTION", raising=False)
    path = REPO_ROOT / relative_path
    name = "legacy_guard_" + path.stem.lower()
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with pytest.raises(SystemExit):
        spec.loader.exec_module(module)


def test_watchdog_emergency_legacy_order_path_has_default_refuse_guard():
    path = REPO_ROOT / "Aegis_Gold" / "watchdog.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "_flatten_all_positions_emergency"
    )
    source = ast.get_source_segment(path.read_text(encoding="utf-8"), function)
    assert 'os.environ.get("AEGIS_ALLOW_LEGACY_EXECUTION") != "1"' in source
    assert source.index("AEGIS_ALLOW_LEGACY_EXECUTION") < source.index("mt5.order_send")
