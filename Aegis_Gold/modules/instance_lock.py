"""Cross-platform OS-level single-instance lock for the Aegis process."""

import os
from pathlib import Path


class SingleInstanceLock:
    """Hold a non-blocking file lock for the lifetime of one process.

    The lock file is intentionally not deleted on release. Unlinking a locked
    file can create two independent inodes and permit a second process to start.
    """

    def __init__(self, lock_path):
        self.path = Path(lock_path).resolve()
        self._handle = None
        self._locked = False

    def acquire(self):
        if self._locked:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+b")
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
                os.fsync(handle.fileno())
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    handle.close()
                    return False
            else:
                import fcntl
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except (BlockingIOError, OSError):
                    handle.close()
                    return False
            self._handle = handle
            self._locked = True
            return True
        except Exception:
            handle.close()
            raise

    def release(self):
        if not self._locked or self._handle is None:
            return
        handle = self._handle
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()
            self._handle = None
            self._locked = False

    def __enter__(self):
        if not self.acquire():
            raise RuntimeError(f"Aegis is already running (lock held: {self.path})")
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.release()
        return False
