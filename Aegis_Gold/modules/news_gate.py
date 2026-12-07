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
