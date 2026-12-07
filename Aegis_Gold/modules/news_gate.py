"""Fail-closed entry gate for unavailable news-calendar data."""
import logging

from config import settings as cfg

logger = logging.getLogger(__name__)


class NewsCalendarGate:
    """Blocks BUY/SELL dispatch while the configured news feed is unavailable."""

    def __init__(self):
        self._logged_candles = set()

    def allows_entry(self, symbol: str, candle_time=None) -> bool:
        if not getattr(cfg, "BLOCK_ENTRIES_WHEN_NEWS_UNAVAILABLE", True):
            return True
        if getattr(cfg, "NEWS_CALENDAR_DATA_AVAILABLE", False):
            return True

        candle_key = (str(symbol), str(candle_time) if candle_time is not None else "UNKNOWN_CANDLE")
        if candle_key not in self._logged_candles:
            self._logged_candles.add(candle_key)
            logger.error(
                "ALL ENTRIES BLOCKED: news calendar unavailable | symbol=%s candle=%s",
                symbol,
                candle_key[1],
            )
        return False

    def apply_to_decision(self, decision, symbol: str, candle_time=None) -> bool:
        """Return False and convert a candidate into WAIT when news is unavailable."""
        if self.allows_entry(symbol, candle_time):
            return True
        decision.action = "WAIT"
        decision.confidence = 0
        decision.news_clear = False
        decision.reason = "NEWS_GATE_BLOCKED | No verified news calendar data available"
        decision.signal_source = "NEWS_GATE"
        return False
