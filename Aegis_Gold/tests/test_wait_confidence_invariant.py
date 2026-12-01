"""Regression tests for the final WAIT confidence invariant."""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from brain.brain import Decision, verify_direction_integrity, compute_eqs


class TestWaitConfidenceInvariant(unittest.TestCase):
    def test_direction_integrity_failure_zeros_confidence(self):
        decision = Decision(
            action="TRADE",
            direction="SELL",
            pattern_direction="BUY",
            confidence=87,
        )
        self.assertFalse(verify_direction_integrity(decision))
        self.assertEqual(decision.action, "WAIT")
        self.assertEqual(decision.confidence, 0)

    def test_missing_authoritative_direction_zeros_confidence(self):
        decision = Decision(action="TRADE", direction="BUY", confidence=75)
        self.assertFalse(verify_direction_integrity(decision))
        self.assertEqual(decision.action, "WAIT")
        self.assertEqual(decision.confidence, 0)

    def test_wait_decision_default_confidence_is_zero(self):
        decision = Decision(action="WAIT", direction="HOLD")
        self.assertEqual(decision.confidence, 0)

    def test_integrity_gate_zeros_confidence_for_every_wait(self):
        decision = Decision(action="WAIT", direction="BUY", confidence=82)
        self.assertTrue(verify_direction_integrity(decision))
        self.assertEqual(decision.confidence, 0)

    def test_missing_meta_decision_engine_fails_closed(self):
        with patch.dict(sys.modules, {"brain.meta_decision_engine": None}):
            result = compute_eqs([], "BUY", 150, 300, symbol="XAUUSD")
        self.assertTrue(result["blocked"])
        self.assertFalse(result["ev_approved"])
        self.assertEqual(result["eqs"], 0.0)
        self.assertEqual(result["block_reason"], "META_DECISION_ENGINE_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
