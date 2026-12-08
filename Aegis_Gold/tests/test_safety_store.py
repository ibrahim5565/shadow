import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path

from modules.safety_store import SafetyStore


class SafetyStoreDailyCapTests(unittest.TestCase):
    def test_counter_persists_after_store_recreation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "safety.sqlite3"
            first = SafetyStore(path)
            self.assertTrue(first.reserve_daily_order(10))
            self.assertTrue(first.reserve_daily_order(10))
            restarted = SafetyStore(path)
            self.assertEqual(restarted.daily_order_count(), 2)

    def test_cap_is_atomic_across_threads(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SafetyStore(Path(tmp) / "safety.sqlite3")
            barrier = threading.Barrier(24)
            outcomes = []
            outcome_lock = threading.Lock()

            def reserve():
                barrier.wait()
                result = store.reserve_daily_order(10)
                with outcome_lock:
                    outcomes.append(result)

            workers = [threading.Thread(target=reserve) for _ in range(24)]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(timeout=20)
            self.assertTrue(all(not worker.is_alive() for worker in workers))
            self.assertEqual(sum(outcomes), 10)
            self.assertEqual(store.daily_order_count(), 10)

    def test_daily_count_uses_utc_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SafetyStore(Path(tmp) / "safety.sqlite3")
            before_midnight = datetime(2026, 12, 7, 23, 59, tzinfo=timezone.utc).timestamp()
            after_midnight = datetime(2026, 12, 8, 0, 1, tzinfo=timezone.utc).timestamp()
            self.assertTrue(store.reserve_daily_order(10, before_midnight))
            self.assertEqual(store.daily_order_count(before_midnight), 1)
            self.assertEqual(store.daily_order_count(after_midnight), 0)

    def test_invalid_cap_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SafetyStore(Path(tmp) / "safety.sqlite3")
            for invalid in (0, -1, True, 1.5):
                self.assertFalse(store.reserve_daily_order(invalid))

    def test_stopout_survives_store_restart_and_is_symbol_specific(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "safety.sqlite3"
            first = SafetyStore(path)
            first.record_stopout("XAUUSD", timestamp=1000.0)
            restarted = SafetyStore(path)
            self.assertEqual(restarted.last_stopout("XAUUSD"), 1000.0)
            self.assertIsNone(restarted.last_stopout("EURUSD"))
            self.assertEqual(restarted.cooldown_remaining("XAUUSD", 300, now=1100.0), 200.0)
            self.assertEqual(restarted.cooldown_remaining("XAUUSD", 300, now=1300.0), 0.0)


if __name__ == "__main__":
    unittest.main()
