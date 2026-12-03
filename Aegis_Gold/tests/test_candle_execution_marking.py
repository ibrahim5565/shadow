"""Candle de-duplication marks a signal traded only after an accepted fill."""
import inspect
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from brain.brain import _decide_impl, mark_candle_traded


def test_signal_creation_does_not_mark_candle_as_traded():
    source = inspect.getsource(_decide_impl)
    assert "_decide_impl._traded_candles[candle_key] =" not in source


def test_mark_candle_traded_records_only_the_supplied_symbol_and_closed_time():
    _decide_impl._traded_candles = {}
    _decide_impl._processed_candles = _decide_impl._traded_candles
    mark_candle_traded("XAUUSD", 1764600000)
    assert "XAUUSD_1764600000" in _decide_impl._traded_candles
    assert _decide_impl._processed_candles is _decide_impl._traded_candles


def test_missing_timestamp_does_not_create_a_dedup_lock():
    _decide_impl._traded_candles = {}
    mark_candle_traded("XAUUSD", None)
    assert _decide_impl._traded_candles == {}


def test_main_marks_primary_and_queued_signals_only_after_gateway_fill():
    main_source = (ROOT / "core" / "main.py").read_text(encoding="utf-8")
    assert 'mark_candle_traded(sym, primary_cand.get("candle_timestamp"))' in main_source
    assert 'mark_candle_traded(sym, queued_cand.get("candle_timestamp"))' in main_source
    assert '"candle_timestamp": _closed_ct' in main_source


def test_main_declares_gateway_candles_closed_only_and_uses_latest_timestamp():
    main_source = (ROOT / "core" / "main.py").read_text(encoding="utf-8")
    assert "candles_are_closed=True" in main_source
    assert "_closed_ct = _extract_candle_time(candles_m5[-1])" in main_source
    assert "forming_candle_time=NONE" in main_source
