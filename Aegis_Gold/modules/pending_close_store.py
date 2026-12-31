"""Durable retry queue for MT5 positions whose close history is not yet complete."""
import json
import math
import os
import tempfile
import threading
import time


class PendingCloseStore:
    """Atomically persist pending close identities and retry deadlines."""
    VERSION = 1

    def __init__(self, path, retry_delay_seconds=5.0):
        self.path = os.path.abspath(os.fspath(path))
        self.retry_delay_seconds = float(retry_delay_seconds)
        if not math.isfinite(self.retry_delay_seconds) or self.retry_delay_seconds <= 0:
            raise ValueError("retry_delay_seconds must be finite and positive")
        self._lock = threading.RLock()

    @staticmethod
    def _record_id(position_ticket, position_id):
        return str(position_id) if position_id is not None else "ticket:%s" % position_ticket

    def _read_locked(self):
        if not os.path.exists(self.path):
            return {"version": self.VERSION, "records": {}}
        with open(self.path, "r", encoding="utf-8") as handle:
            state = json.load(handle)
        if not isinstance(state, dict) or state.get("version") != self.VERSION:
            raise ValueError("unsupported pending-close state format")
        records = state.get("records")
        if not isinstance(records, dict):
            raise ValueError("pending-close records must be an object")
        for record_id, record in records.items():
            if not isinstance(record_id, str) or not isinstance(record, dict):
                raise ValueError("invalid pending-close record")
            ticket, symbol = record.get("position_ticket"), record.get("symbol")
            deadline, attempts = record.get("next_retry_at"), record.get("attempts")
            if type(ticket) is not int or ticket <= 0:
                raise ValueError("invalid pending-close position ticket")
            if not isinstance(symbol, str) or not symbol.strip():
                raise ValueError("invalid pending-close symbol")
            if (not isinstance(deadline, (int, float)) or isinstance(deadline, bool)
                    or not math.isfinite(float(deadline)) or float(deadline) < 0):
                raise ValueError("invalid pending-close retry deadline")
            if type(attempts) is not int or attempts < 0:
                raise ValueError("invalid pending-close attempt count")
        return state

    def _write_locked(self, state):
        parent = os.path.dirname(self.path)
        os.makedirs(parent, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=os.path.basename(self.path) + ".",
                                         suffix=".tmp", dir=parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(state, handle, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
            if os.name != "nt":
                try:
                    directory_fd = os.open(parent, os.O_RDONLY)
                    try:
                        os.fsync(directory_fd)
                    finally:
                        os.close(directory_fd)
                except OSError:
                    pass
        except Exception:
            try:
                os.remove(temporary)
            except OSError:
                pass
            raise

    def load(self):
        with self._lock:
            state = self._read_locked()
            return [dict(record, record_id=key) for key, record in state["records"].items()]

    def add(self, position_ticket, position_id, symbol, now=None):
        if type(position_ticket) is not int or position_ticket <= 0:
            raise ValueError("position_ticket must be a positive integer")
        if position_id is not None and (type(position_id) is not int or position_id <= 0):
            raise ValueError("position_id must be positive or None")
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("symbol is required")
        current = time.time() if now is None else float(now)
        if not math.isfinite(current) or current < 0:
            raise ValueError("now must be finite and non-negative")
        key = self._record_id(position_ticket, position_id)
        with self._lock:
            state = self._read_locked()
            old = state["records"].get(key, {})
            record = {
                "position_ticket": position_ticket, "position_id": position_id,
                "symbol": symbol.strip(), "attempts": int(old.get("attempts", 0)),
                "next_retry_at": float(old.get("next_retry_at", current)),
                "created_at": float(old.get("created_at", current)),
            }
            state["records"][key] = record
            self._write_locked(state)
            return dict(record, record_id=key)

    def due(self, now=None):
        current = time.time() if now is None else float(now)
        if not math.isfinite(current) or current < 0:
            raise ValueError("now must be finite and non-negative")
        with self._lock:
            state = self._read_locked()
            return [dict(r, record_id=k) for k, r in state["records"].items()
                    if float(r["next_retry_at"]) <= current]

    def defer(self, record_id, now=None):
        current = time.time() if now is None else float(now)
        if not math.isfinite(current) or current < 0:
            raise ValueError("now must be finite and non-negative")
        with self._lock:
            state = self._read_locked()
            record = state["records"].get(str(record_id))
            if record is None:
                raise KeyError("pending close record does not exist")
            record["attempts"] += 1
            record["next_retry_at"] = current + self.retry_delay_seconds
            self._write_locked(state)
            return dict(record, record_id=str(record_id))

    def is_clear_for_entry(self):
        """Return True only when durable state is readable and no close is pending."""
        return not self.load()

    def remove(self, record_id):
        with self._lock:
            state = self._read_locked()
            if str(record_id) not in state["records"]:
                return False
            del state["records"][str(record_id)]
            self._write_locked(state)
            return True
