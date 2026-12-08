"""Isolated entry-safety policy; intentionally not wired into the trading path.

Integration requirements before use:
- Supply a durable, UTC-day trade count (not RiskManager.daily_trades alone).
- Supply current open position symbols from the broker immediately before dispatch.
- Supply the timestamp/identity of the closed M5 candle that generated the signal.
- Configure max_spread_to_sl_ratio from validated broker-cost research. None fails closed.
- Call reserve_entry immediately before order dispatch; clear/rebuild reservations on restart.
- Keep the symbol reservation until broker confirms the position has closed; release it
  after a confirmed rejected entry or confirmed position close.

This module does not submit, modify, or close orders.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from threading import Lock
from typing import Hashable, Iterable
import math


@dataclass(frozen=True)
class EntrySafetyConfig:
    max_daily_trades: int
    min_lot: float = 0.01
    max_lot: float = 0.01
    max_spread_to_sl_ratio: float | None = None
    max_positions_per_symbol: int = 1


@dataclass(frozen=True)
class EntryGateResult:
    allowed: bool
    reason: str


class EntrySafetyGuard:
    """Thread-safe, in-memory entry reservation checks for later reviewed integration."""

    def __init__(self, config: EntrySafetyConfig):
        if config.max_daily_trades <= 0:
            raise ValueError("max_daily_trades must be positive")
        if config.min_lot <= 0 or config.max_lot < config.min_lot:
            raise ValueError("invalid lot bounds")
        if config.max_positions_per_symbol != 1:
            raise ValueError("this policy currently supports exactly one position per symbol")
        if config.max_spread_to_sl_ratio is not None and not (
            math.isfinite(config.max_spread_to_sl_ratio) and config.max_spread_to_sl_ratio > 0
        ):
            raise ValueError("max_spread_to_sl_ratio must be finite and positive")
        self.config = config
        self._reserved_candles: set[tuple[str, Hashable]] = set()
        self._reserved_symbols: set[str] = set()
        self._lock = Lock()

    def validate_entry(self, **kwargs) -> EntryGateResult:
        """Run the complete policy without mutating this guard's reservations."""
        probe = EntrySafetyGuard(self.config)
        return probe.reserve_entry(**kwargs)

    def reserve_entry(
        self,
        *,
        symbol: str,
        candle_id: Hashable,
        open_position_symbols: Iterable[str],
        daily_trade_count: int,
        lot: float,
        broker_max_lot: float,
        volume_step: float,
        spread_points: float,
        sl_points: float,
    ) -> EntryGateResult:
        """Validate and reserve one symbol/candle entry; no broker action is performed."""
        if not symbol or candle_id is None:
            return EntryGateResult(False, "MISSING_SYMBOL_OR_CANDLE_ID")
        if isinstance(daily_trade_count, bool) or daily_trade_count < 0:
            return EntryGateResult(False, "INVALID_DAILY_TRADE_COUNT")
        if daily_trade_count >= self.config.max_daily_trades:
            return EntryGateResult(False, "DAILY_TRADE_CAP")
        if symbol in set(open_position_symbols):
            return EntryGateResult(False, "POSITION_ALREADY_OPEN_FOR_SYMBOL")

        try:
            lot_d = Decimal(str(lot))
            min_d = Decimal(str(self.config.min_lot))
            max_d = min(Decimal(str(self.config.max_lot)), Decimal(str(broker_max_lot)))
            step_d = Decimal(str(volume_step))
        except (InvalidOperation, ValueError):
            return EntryGateResult(False, "INVALID_LOT_SPECIFICATION")
        if not all(x.is_finite() for x in (lot_d, min_d, max_d, step_d)):
            return EntryGateResult(False, "NONFINITE_LOT_SPECIFICATION")
        if step_d <= 0 or lot_d < min_d or lot_d > max_d:
            return EntryGateResult(False, "LOT_OUT_OF_ALLOWED_RANGE")
        if (lot_d / step_d) != (lot_d / step_d).to_integral_value():
            return EntryGateResult(False, "LOT_NOT_ALIGNED_TO_BROKER_STEP")

        if self.config.max_spread_to_sl_ratio is None:
            return EntryGateResult(False, "SPREAD_TO_SL_LIMIT_NOT_CONFIGURED")
        if not all(math.isfinite(float(v)) for v in (spread_points, sl_points)):
            return EntryGateResult(False, "INVALID_SPREAD_OR_STOP")
        if spread_points < 0 or sl_points <= 0:
            return EntryGateResult(False, "INVALID_SPREAD_OR_STOP")
        if spread_points / sl_points > self.config.max_spread_to_sl_ratio:
            return EntryGateResult(False, "SPREAD_TOO_LARGE_RELATIVE_TO_SL")

        key = (symbol, candle_id)
        with self._lock:
            if key in self._reserved_candles:
                return EntryGateResult(False, "ORDER_ALREADY_RESERVED_FOR_SYMBOL_CANDLE")
            if symbol in self._reserved_symbols:
                return EntryGateResult(False, "POSITION_ALREADY_OPEN_OR_ENTRY_PENDING")
            self._reserved_candles.add(key)
            self._reserved_symbols.add(symbol)
        return EntryGateResult(True, "ENTRY_RESERVED")

    def release_symbol_after_close(self, symbol: str) -> None:
        """Release the per-symbol reservation only after broker confirms the position closed."""
        with self._lock:
            self._reserved_symbols.discard(symbol)

    def release_failed_entry(self, symbol: str, candle_id: Hashable) -> None:
        """Release both reservations only after broker confirms the entry was rejected."""
        with self._lock:
            self._reserved_symbols.discard(symbol)
            self._reserved_candles.discard((symbol, candle_id))

    def clear_reservations(self) -> None:
        """Clear in-memory reservations only after broker reconciliation on restart."""
        with self._lock:
            self._reserved_candles.clear()
            self._reserved_symbols.clear()
