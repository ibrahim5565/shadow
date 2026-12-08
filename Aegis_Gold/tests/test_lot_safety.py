import unittest

from modules.lot_safety import clamp_lot_override, validate_order_lot


class LotSafetyTests(unittest.TestCase):
    def test_override_is_clamped_after_override(self):
        self.assertEqual(clamp_lot_override(0.50, 0.01), 0.01)
        self.assertEqual(clamp_lot_override(0.005, 0.01), 0.005)

    def test_non_positive_override_falls_back_to_normal_sizing(self):
        self.assertIsNone(clamp_lot_override(0.0, 0.01))
        self.assertIsNone(clamp_lot_override(-0.1, 0.01))

    def test_invalid_override_or_cap_fails_closed(self):
        self.assertEqual(clamp_lot_override(float("nan"), 0.01), 0.0)
        self.assertEqual(clamp_lot_override(0.1, 0.0), 0.0)

    def test_gateway_rejects_non_positive_and_over_cap_lots(self):
        self.assertEqual(validate_order_lot(0, 0.01), (False, "LOT_NON_POSITIVE_OR_NONFINITE"))
        self.assertEqual(validate_order_lot(-0.01, 0.01), (False, "LOT_NON_POSITIVE_OR_NONFINITE"))
        self.assertEqual(validate_order_lot(0.02, 0.01), (False, "LOT_ABOVE_SYMBOL_CAP"))

    def test_gateway_accepts_only_valid_bounded_lot(self):
        self.assertEqual(validate_order_lot(0.01, 0.01), (True, "LOT_VALID"))


if __name__ == "__main__":
    unittest.main()
