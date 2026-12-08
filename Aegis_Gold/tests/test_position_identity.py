import unittest
from types import SimpleNamespace

from modules.position_identity import position_id_from_deal


class PositionIdentityTests(unittest.TestCase):
    def test_uses_position_id_from_exact_mt5_deal(self):
        deal = SimpleNamespace(ticket=501, position_id=9001)
        self.assertEqual(position_id_from_deal(501, [deal]), 9001)

    def test_does_not_fall_back_to_nonmatching_deal_or_order_ticket(self):
        unrelated = SimpleNamespace(ticket=502, position_id=9002)
        self.assertIsNone(position_id_from_deal(501, [unrelated]))

    def test_missing_or_invalid_deal_fails_closed(self):
        self.assertIsNone(position_id_from_deal(0, []))
        self.assertIsNone(position_id_from_deal(501, None))
        self.assertIsNone(position_id_from_deal(501, [SimpleNamespace(ticket=501, position_id=0)]))


if __name__ == "__main__":
    unittest.main()

    def test_journal_close_match_uses_position_id_not_order_id(self):
        from modules.position_identity import journal_row_matches_position_id

        row = {"trade_id": "501", "position_id": "9001"}
        self.assertTrue(journal_row_matches_position_id(row, 9001))
        self.assertFalse(journal_row_matches_position_id(row, 501))
