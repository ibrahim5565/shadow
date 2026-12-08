"""Durable, process-safe safety counters for Aegis.

This module is deliberately independent of MT5 so its persistence semantics can
be tested on every platform. All day boundaries are UTC.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


class SafetyStore:
    def __init__(self, database_path: str | Path):
        self.database_path = str(database_path)
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        with self._session() as connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS daily_order_counts (
                    utc_day TEXT PRIMARY KEY,
                    order_count INTEGER NOT NULL CHECK(order_count >= 0)
                )"""
            )
            connection.execute(
                """CREATE TABLE IF NOT EXISTS symbol_stopouts (
                    symbol TEXT PRIMARY KEY,
                    stopped_at_utc REAL NOT NULL
                )"""
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=15, isolation_level=None)
        connection.execute("PRAGMA busy_timeout=15000")
        # Rollback journal avoids persistent -wal/-shm handles on Windows.
        connection.execute("PRAGMA journal_mode=DELETE")
        connection.execute("PRAGMA synchronous=FULL")
        return connection

    @contextmanager
    def _session(self):
        connection = self._connect()
        try:
            yield connection
        finally:
            connection.close()

    @staticmethod
    def utc_day(timestamp: float | None = None) -> str:
        moment = datetime.now(timezone.utc) if timestamp is None else datetime.fromtimestamp(
            timestamp, timezone.utc
        )
        return moment.date().isoformat()

    def daily_order_count(self, timestamp: float | None = None) -> int:
        day = self.utc_day(timestamp)
        with self._session() as connection:
            row = connection.execute(
                "SELECT order_count FROM daily_order_counts WHERE utc_day = ?", (day,)
            ).fetchone()
        return int(row[0]) if row else 0

    def reserve_daily_order(self, cap: int, timestamp: float | None = None) -> bool:
        """Atomically consume one order slot; fail closed for invalid caps or DB errors."""
        if isinstance(cap, bool) or not isinstance(cap, int) or cap <= 0:
            return False
        day = self.utc_day(timestamp)
        try:
            with self._session() as connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT order_count FROM daily_order_counts WHERE utc_day = ?", (day,)
                ).fetchone()
                current = int(row[0]) if row else 0
                if current >= cap:
                    connection.execute("ROLLBACK")
                    return False
                connection.execute(
                    """INSERT INTO daily_order_counts (utc_day, order_count)
                       VALUES (?, 1)
                       ON CONFLICT(utc_day) DO UPDATE SET order_count = order_count + 1""",
                    (day,),
                )
                connection.execute("COMMIT")
            return True
        except sqlite3.Error:
            return False

    def record_stopout(self, symbol: str, timestamp: float | None = None) -> None:
        """Persist the most recent stop-out time for a symbol (UTC epoch seconds)."""
        if not symbol:
            raise ValueError("symbol is required")
        stopped_at = datetime.now(timezone.utc).timestamp() if timestamp is None else float(timestamp)
        if stopped_at < 0:
            raise ValueError("stop-out timestamp must be non-negative")
        with self._session() as connection:
            connection.execute(
                """INSERT INTO symbol_stopouts (symbol, stopped_at_utc)
                   VALUES (?, ?)
                   ON CONFLICT(symbol) DO UPDATE SET stopped_at_utc = excluded.stopped_at_utc""",
                (symbol, stopped_at),
            )

    def last_stopout(self, symbol: str) -> float | None:
        if not symbol:
            return None
        with self._session() as connection:
            row = connection.execute(
                "SELECT stopped_at_utc FROM symbol_stopouts WHERE symbol = ?", (symbol,)
            ).fetchone()
        return float(row[0]) if row else None

    def cooldown_remaining(
        self, symbol: str, cooldown_seconds: int, now: float | None = None
    ) -> float:
        if isinstance(cooldown_seconds, bool) or cooldown_seconds < 0:
            raise ValueError("cooldown_seconds must be non-negative")
        stopped_at = self.last_stopout(symbol)
        if stopped_at is None:
            return 0.0
        current = datetime.now(timezone.utc).timestamp() if now is None else float(now)
        return max(0.0, float(cooldown_seconds) - max(0.0, current - stopped_at))
