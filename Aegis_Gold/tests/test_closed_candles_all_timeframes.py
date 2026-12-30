"""All gateway candle timeframes use MT5 shift 1, never the forming bar."""

import ast
from pathlib import Path

from modules.closed_candles import copy_closed_rates


ROOT = Path(__file__).resolve().parents[1]
TIMEFRAME_METHODS = {
    "get_candles_m1": "TIMEFRAME_M1",
    "get_candles_m5": "TIMEFRAME_M5",
    "get_candles_m15": "TIMEFRAME_M15",
    "get_candles_m30": "TIMEFRAME_M30",
    "get_candles_h1": "TIMEFRAME_H1",
    "get_candles_h4": "TIMEFRAME_H4",
}


class FakeMT5:
    def __init__(self):
        self.calls = []
        self.rows = ["forming", "closed-1", "closed-2", "closed-3"]

    def copy_rates_from_pos(self, symbol, timeframe, start_pos, count):
        self.calls.append((symbol, timeframe, start_pos, count))
        return self.rows[start_pos:start_pos + count]


def _direct_mt5_rate_fetches(source):
    tree = ast.parse(source)
    names = {"copy_rates_from_pos", "copy_rates_from", "copy_rates_range"}
    return [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in names
    ]


def test_closed_rates_helper_requests_shift_one_for_every_timeframe():
    fake = FakeMT5()
    for timeframe in range(len(TIMEFRAME_METHODS)):
        result = copy_closed_rates(fake, "XAUUSD", timeframe, 3)
        assert result == ["closed-1", "closed-2", "closed-3"]
        assert fake.calls[-1] == ("XAUUSD", timeframe, 1, 3)


def test_each_gateway_timeframe_method_delegates_to_closed_rates_helper():
    source = (ROOT / "modules" / "mt5_gateway.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    gateway = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "MT5Gateway")
    methods = {node.name: node for node in gateway.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    for method_name, timeframe_name in TIMEFRAME_METHODS.items():
        node = methods[method_name]
        calls = [
            call for call in ast.walk(node)
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == "_get_closed_rates"
        ]
        assert len(calls) == 1, method_name
        assert any(
            isinstance(arg, ast.Attribute) and arg.attr == timeframe_name
            for arg in calls[0].args
        ), method_name
        assert not _direct_mt5_rate_fetches(ast.unparse(node)), method_name


def test_core_live_path_uses_gateway_closed_m1_and_m5_data_only():
    source = (ROOT / "core" / "main.py").read_text(encoding="utf-8")
    assert "gateway.get_candles_m5" in source
    assert "gateway.get_candles_m1" in source
    assert not _direct_mt5_rate_fetches(source)


def test_optional_mt5_candle_readers_also_use_closed_shift_helper():
    files = (
        ROOT / "brain" / "ai_supervisor.py",
        ROOT / "brain" / "multi_timeframe_analyzer.py",
        ROOT / "brain" / "train_egarch.py",
    )
    for path in files:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        assert not _direct_mt5_rate_fetches(source), path.name
        assert any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "copy_closed_rates"
            for node in ast.walk(tree)
        ), path.name
