import unittest

from modules.entry_paths import ranked_entry_allowed, queued_entry_allowed
from modules.entry_safety import EntryGateResult


class FakeGateway:
    def __init__(self, allowed):
        self.allowed = allowed
        self.calls = []

    def validate_entry(self, *args):
        self.calls.append(args)
        return EntryGateResult(self.allowed, "TEST_ALLOWED" if self.allowed else "TEST_BLOCKED")


class EntryPathIntegrationTests(unittest.TestCase):
    def _kwargs(self):
        return dict(
            symbol="XAUUSD",
            direction="BUY",
            lot=0.01,
            tp_points=100,
            sl_points=50,
            safety_context={"candle_id": 1783080000, "spread_points": 5},
        )

    def test_ranked_path_calls_policy_and_blocks_denial(self):
        gateway = FakeGateway(False)
        allowed, reason = ranked_entry_allowed(gateway, **self._kwargs())
        self.assertFalse(allowed)
        self.assertEqual(reason, "TEST_BLOCKED")
        self.assertEqual(len(gateway.calls), 1)

    def test_queued_path_calls_policy_and_blocks_denial(self):
        gateway = FakeGateway(False)
        allowed, reason = queued_entry_allowed(gateway, **self._kwargs())
        self.assertFalse(allowed)
        self.assertEqual(reason, "TEST_BLOCKED")
        self.assertEqual(len(gateway.calls), 1)

    def test_ranked_and_queued_paths_allow_only_explicit_policy_approval(self):
        for route in (ranked_entry_allowed, queued_entry_allowed):
            gateway = FakeGateway(True)
            allowed, reason = route(gateway, **self._kwargs())
            self.assertTrue(allowed)
            self.assertEqual(reason, "TEST_ALLOWED")


if __name__ == "__main__":
    unittest.main()
