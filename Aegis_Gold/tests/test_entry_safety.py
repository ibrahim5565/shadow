import unittest

from modules.entry_safety import EntrySafetyConfig, EntrySafetyGuard


class EntrySafetyGuardTests(unittest.TestCase):
    def setUp(self):
        self.guard = EntrySafetyGuard(EntrySafetyConfig(
            max_daily_trades=20,
            min_lot=0.01,
            max_lot=0.01,
            max_spread_to_sl_ratio=0.25,  # Test fixture only; not a production recommendation.
        ))
        self.kwargs = dict(
            symbol="XAUUSD",
            candle_id=1783080000,
            open_position_symbols=[],
            daily_trade_count=0,
            lot=0.01,
            broker_max_lot=10.0,
            volume_step=0.01,
            spread_points=5,
            sl_points=100,
        )

    def test_allows_valid_entry_reservation(self):
        result = self.guard.reserve_entry(**self.kwargs)
        self.assertTrue(result.allowed)
        self.assertEqual(result.reason, "ENTRY_RESERVED")

    def test_one_position_per_symbol(self):
        result = self.guard.reserve_entry(**{**self.kwargs, "open_position_symbols": ["XAUUSD"]})
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "POSITION_ALREADY_OPEN_FOR_SYMBOL")

    def test_one_order_per_symbol_per_candle(self):
        self.assertTrue(self.guard.reserve_entry(**self.kwargs).allowed)
        result = self.guard.reserve_entry(**self.kwargs)
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "ORDER_ALREADY_RESERVED_FOR_SYMBOL_CANDLE")

    def test_one_pending_or_open_entry_blocks_later_candles(self):
        self.assertTrue(self.guard.reserve_entry(**self.kwargs).allowed)
        result = self.guard.reserve_entry(**{**self.kwargs, "candle_id": 1783080300})
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "POSITION_ALREADY_OPEN_OR_ENTRY_PENDING")

    def test_next_candle_allowed_only_after_position_close(self):
        self.assertTrue(self.guard.reserve_entry(**self.kwargs).allowed)
        self.guard.release_symbol_after_close("XAUUSD")
        result = self.guard.reserve_entry(**{**self.kwargs, "candle_id": 1783080300})
        self.assertTrue(result.allowed)

    def test_daily_cap_blocks_at_limit(self):
        result = self.guard.reserve_entry(**{**self.kwargs, "daily_trade_count": 20})
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "DAILY_TRADE_CAP")

    def test_zero_and_half_lot_are_rejected(self):
        for lot in (0.0, 0.5):
            with self.subTest(lot=lot):
                result = self.guard.reserve_entry(**{**self.kwargs, "lot": lot})
                self.assertFalse(result.allowed)
                self.assertEqual(result.reason, "LOT_OUT_OF_ALLOWED_RANGE")

    def test_lot_must_match_broker_step(self):
        guard = EntrySafetyGuard(EntrySafetyConfig(
            max_daily_trades=20,
            min_lot=0.01,
            max_lot=0.02,
            max_spread_to_sl_ratio=0.25,
        ))
        result = guard.reserve_entry(**{**self.kwargs, "lot": 0.015, "volume_step": 0.01})
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "LOT_NOT_ALIGNED_TO_BROKER_STEP")

    def test_spread_to_sl_gate_blocks_bad_ratio(self):
        result = self.guard.reserve_entry(**{**self.kwargs, "spread_points": 30, "sl_points": 100})
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "SPREAD_TOO_LARGE_RELATIVE_TO_SL")

    def test_missing_spread_ratio_configuration_fails_closed(self):
        guard = EntrySafetyGuard(EntrySafetyConfig(max_daily_trades=20))
        result = guard.reserve_entry(**self.kwargs)
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "SPREAD_TO_SL_LIMIT_NOT_CONFIGURED")

    def test_rejected_entry_does_not_consume_candle_reservation(self):
        bad = self.guard.reserve_entry(**{**self.kwargs, "spread_points": 30})
        self.assertFalse(bad.allowed)
        good = self.guard.reserve_entry(**self.kwargs)
        self.assertTrue(good.allowed)


if __name__ == "__main__":
    unittest.main()
