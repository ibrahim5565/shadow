"""Cross-platform OS-backed single-instance lock.

The lock file is intentionally retained. The kernel releases the advisory lock
when the process exits or crashes, so stale PID text never authorizes deletion.
"""
from __future__ import annotations

import os
from pathlib import Path


class SingleInstanceLock:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._file = None
        self._locked = False

    def acquire(self) -> bool:
        if self._locked:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+", encoding="utf-8")
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                if self.path.stat().st_size == 0:
                    handle.write(" ")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            handle.seek(0)
            handle.truncate()
            handle.write(f"{os.getpid()}\\n")
            handle.flush()
            os.fsync(handle.fileno())
            self._file = handle
            self._locked = True
            return True
        except (OSError, BlockingIOError):
            handle.close()
            return False
        except Exception:
            handle.close()
            raise

    def release(self) -> None:
        if not self._locked or self._file is None:
            return
        handle = self._file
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
            self._file = None
            self._locked = False

    def __enter__(self):
        if not self.acquire():
            raise RuntimeError(f"Another Aegis instance owns lock: {self.path}")
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()
