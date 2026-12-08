import tempfile
import unittest
from pathlib import Path

from modules.instance_lock import SingleInstanceLock


class SingleInstanceLockTests(unittest.TestCase):
    def test_second_owner_is_rejected_until_first_releases(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bot.lock"
            first = SingleInstanceLock(path)
            second = SingleInstanceLock(path)
            self.assertTrue(first.acquire())
            try:
                self.assertFalse(second.acquire())
            finally:
                first.release()
            self.assertTrue(second.acquire())
            second.release()

    def test_lock_file_is_retained_after_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bot.lock"
            lock = SingleInstanceLock(path)
            self.assertTrue(lock.acquire())
            lock.release()
            self.assertTrue(path.exists())
            self.assertTrue(path.read_text(encoding="utf-8").strip().isdigit())


if __name__ == "__main__":
    unittest.main()
