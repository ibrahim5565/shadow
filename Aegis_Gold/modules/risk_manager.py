"""
Aegis-Gold v6.0 — Risk Manager
9-layer protection. Fully symbol-aware.
"""

import os
import time
import json
import math
import logging
import tempfile
import threading
from contextlib import contextmanager
from collections import deque
from datetime import datetime, timezone

from typing import Optional
from config import settings as cfg

logger = logging.getLogger("aegis.risk")
LOCKFILE = os.path.join(os.path.dirname(__file__), "..", "data", "lockfile.json")


DAILY_ORDER_COUNTER_FILE = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "data", "daily_order_counter.json")
)
SYMBOL_STOP_OUT_COOLDOWNS_FILE = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "data", "symbol_stopout_cooldowns.json")
)


_STATE_FILE_THREAD_LOCKS = {}
_STATE_FILE_THREAD_LOCKS_GUARD = threading.Lock()


@contextmanager
def _exclusive_state_file_lock(lock_path: str):
    """Serialize same-process threads and other processes on the same state path."""
    normalized_path = os.path.normcase(os.path.abspath(lock_path))
    with _STATE_FILE_THREAD_LOCKS_GUARD:
        thread_lock = _STATE_FILE_THREAD_LOCKS.setdefault(
            normalized_path, threading.Lock()
        )

    # The local mutex is necessary on Windows because OS byte-range locks are
    # not a sufficient same-process thread mutex. Keep the OS lock as the
    # inter-process coordination layer.
    with thread_lock:
        os.makedirs(os.path.dirname(normalized_path), exist_ok=True)
        handle = open(normalized_path, "a+b")
        locked = False
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"\\0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            locked = True
            yield
        finally:
            if locked:
                if os.name == "nt":
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            handle.close()


def _atomic_write_json(path: str, payload: dict) -> None:
    """Atomically replace a JSON state file in the same directory."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, temporary_path = tempfile.mkstemp(
        prefix=os.path.basename(path) + ".",
        suffix=".tmp",
        dir=parent,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
        if os.name != "nt":
            try:
                dir_fd = os.open(parent, os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                # The file replacement is already atomic; directory fsync is best-effort.
                pass
    except Exception:
        try:
            if os.path.exists(temporary_path):
                os.remove(temporary_path)
        except OSError:
            pass
        raise


class RiskManager:
    """9-layer risk protection system."""

    def __init__(self, gateway):
        self.gateway       = gateway
        self._tg_send      = None

        # Daily state
        self.start_equity        : float = 0.0
        self.daily_trades        : int   = 0
        self.daily_order_counter_path = DAILY_ORDER_COUNTER_FILE
        self.symbol_stopout_cooldowns_path = SYMBOL_STOP_OUT_COOLDOWNS_FILE
        self._daily_order_state_healthy = True
        self._symbol_cooldown_write_failed = False
        self._pending_close_state_check = None
        self.session_trades      : dict  = {"ASIAN": 0, "LONDON": 0, "NY": 0, "OVERLAP": 0}
        self.today_date          : str   = ""
        self.today_wins          : int   = 0
        self.today_losses        : int   = 0

        # Consecutive loss tracking
        self.consecutive_losses  : int   = 0
        self.is_paused           : bool  = False
        self.pause_until         : float = 0.0

        # Equity curve
        self.recent_pnls         : deque = deque(maxlen=20)

        # Manual overrides
        self.stop_today          : bool  = False
        self.daily_loss_lock_active: bool = False
        self.manual_pause        : bool  = False

        # Open trade times {ticket: open_time}
        self.open_trade_times    : dict  = {}

        # Trades-per-minute tracking
        self.trade_timestamps: list = []
        
        # Loss cooldown tracking
        self.last_loss_time: float = 0.0
        
        # Duplicate direction tracking {symbol: {"direction": str, "time": float}}
        self.last_trade_info: dict = {}
        
        # Global lot size override
        self.lot_override: float = 0.0

        # Dynamic TP: track peak profit (pts) per ticket {ticket: peak_pts}
        self._peak_profit_pts: dict = {}
        # Track last TP modification time per ticket {ticket: timestamp}
        self._last_tp_modify: dict = {}

        # Module 4: Kelly sizer state
        self._kelly_lot_last: float = 0.0        # last computed Kelly lot
        self._kelly_hard_cap_active: bool = False # was 2% hard cap the binding constraint?
        self._cvar_alert_sent: bool = False       # prevent duplicate Telegram alerts per session
        self._partial_taken_tickets: set = set()   # set of ticket IDs where partial TP was taken

    # ── Durable entry-risk state ───────────────────────────────

    @staticmethod
    def _utc_date_string() -> str:
        return datetime.now(timezone.utc).date().isoformat()

    def _load_daily_order_state_locked(self):
        """Read daily order reservations while caller holds the counter lock."""
        path = self.daily_order_counter_path
        today = self._utc_date_string()
        if not os.path.exists(path):
            return {"version": 1, "utc_date": today, "reserved_orders": 0}

        try:
            with open(path, "r", encoding="utf-8") as handle:
                state = json.load(handle)
            if not isinstance(state, dict) or state.get("version") != 1:
                return None
            stored_date = state.get("utc_date")
            if not isinstance(stored_date, str):
                return None
            parsed_date = datetime.strptime(stored_date, "%Y-%m-%d").date().isoformat()
            count = state.get("reserved_orders")
            if type(count) is not int or count < 0:
                return None
            if parsed_date > today:
                logger.critical("[RISK GATE] Daily order counter date is in the future; blocking entries")
                return None
            if parsed_date < today:
                state = {"version": 1, "utc_date": today, "reserved_orders": 0}
                _atomic_write_json(path, state)
            return state
        except Exception as exc:
            logger.critical("[RISK GATE] Daily order counter unreadable; blocking entries: %s", exc)
            return None

    def _read_daily_order_state(self):
        try:
            lock_path = self.daily_order_counter_path + ".lock"
            with _exclusive_state_file_lock(lock_path):
                state = self._load_daily_order_state_locked()
            if state is None:
                self._daily_order_state_healthy = False
                self.daily_trades = -1
                return None
            self._daily_order_state_healthy = True
            self.daily_trades = state["reserved_orders"]
            return state
        except Exception as exc:
            logger.critical("[RISK GATE] Daily order counter lock/read failed; blocking entries: %s", exc)
            self._daily_order_state_healthy = False
            self.daily_trades = -1
            return None

    def reserve_daily_order(self) -> bool:
        """Atomically persist one UTC-day order reservation before MT5 dispatch.

        Reservations are intentionally not rolled back on broker rejection or an
        uncertain response: the safety counter counts attempted dispatches.
        """
        try:
            lock_path = self.daily_order_counter_path + ".lock"
            with _exclusive_state_file_lock(lock_path):
                state = self._load_daily_order_state_locked()
                if state is None:
                    self._daily_order_state_healthy = False
                    self.daily_trades = -1
                    return False

                limit = int(getattr(cfg, "MAX_DAILY_TRADES", 0))
                if limit <= 0 or state["reserved_orders"] >= limit:
                    self._daily_order_state_healthy = True
                    self.daily_trades = state["reserved_orders"]
                    return False

                state["reserved_orders"] += 1
                _atomic_write_json(self.daily_order_counter_path, state)
                self.daily_trades = state["reserved_orders"]
                self._daily_order_state_healthy = True
                return True
        except Exception as exc:
            logger.critical("[RISK GATE] Could not atomically reserve daily order; blocking dispatch: %s", exc)
            self._daily_order_state_healthy = False
            self.daily_trades = -1
            return False

    def _load_symbol_cooldowns_locked(self):
        """Read symbol stop-out cooldowns while caller holds the state lock."""
        path = self.symbol_stopout_cooldowns_path
        if not os.path.exists(path):
            return {"version": 1, "symbols": {}}
        try:
            with open(path, "r", encoding="utf-8") as handle:
                state = json.load(handle)
            if not isinstance(state, dict) or state.get("version") != 1:
                return None
            symbols = state.get("symbols")
            if not isinstance(symbols, dict):
                return None
            for symbol, record in symbols.items():
                if not isinstance(symbol, str) or not symbol or not isinstance(record, dict):
                    return None
                until = record.get("cooldown_until_utc")
                stopped_at = record.get("last_stopout_utc")
                if (
                    not isinstance(until, (int, float)) or isinstance(until, bool)
                    or not math.isfinite(float(until)) or float(until) < 0
                    or not isinstance(stopped_at, (int, float)) or isinstance(stopped_at, bool)
                    or not math.isfinite(float(stopped_at)) or float(stopped_at) < 0
                ):
                    return None
            return state
        except Exception as exc:
            logger.critical("[RISK GATE] Symbol stop-out cooldown state unreadable; blocking entries: %s", exc)
            return None

    def _read_symbol_cooldowns(self):
        try:
            lock_path = self.symbol_stopout_cooldowns_path + ".lock"
            with _exclusive_state_file_lock(lock_path):
                state = self._load_symbol_cooldowns_locked()
            return state
        except Exception as exc:
            logger.critical("[RISK GATE] Symbol cooldown lock/read failed; blocking entries: %s", exc)
            return None

    def symbol_stopout_cooldown_left(self, symbol: str, now: Optional[float] = None):
        """Return seconds remaining, or None when cooldown state cannot be trusted."""
        state = self._read_symbol_cooldowns()
        if state is None:
            return None
        normalized_symbol = str(symbol or "").strip().upper()
        if not normalized_symbol:
            return None
        record = state["symbols"].get(normalized_symbol)
        if not record:
            return 0.0
        current_time = time.time() if now is None else float(now)
        return max(0.0, float(record["cooldown_until_utc"]) - current_time)

    def record_symbol_stopout(self, symbol: str, now: Optional[float] = None) -> bool:
        """Persist a symbol-specific cooldown after a realized losing close."""
        normalized_symbol = str(symbol or "").strip().upper()
        if not normalized_symbol:
            self._symbol_cooldown_write_failed = True
            logger.critical("[RISK GATE] Stop-out symbol missing; blocking entries")
            return False
        current_time = time.time() if now is None else float(now)
        try:
            duration = float(getattr(cfg, "COOLDOWN_AFTER_LOSS_SEC", 900))
            if not math.isfinite(duration) or duration < 0:
                raise ValueError("COOLDOWN_AFTER_LOSS_SEC must be finite and non-negative")

            lock_path = self.symbol_stopout_cooldowns_path + ".lock"
            with _exclusive_state_file_lock(lock_path):
                state = self._load_symbol_cooldowns_locked()
                if state is None:
                    raise ValueError("existing symbol cooldown state is unreadable")
                state["symbols"][normalized_symbol] = {
                    "last_stopout_utc": current_time,
                    "cooldown_until_utc": current_time + duration,
                }
                _atomic_write_json(self.symbol_stopout_cooldowns_path, state)
            self._symbol_cooldown_write_failed = False
            return True
        except Exception as exc:
            self._symbol_cooldown_write_failed = True
            logger.critical("[RISK GATE] Failed to persist %s stop-out cooldown; blocking entries: %s",
                            normalized_symbol, exc)
            return False


    def set_pending_close_state_check(self, callback):
        """Install a fail-closed check for unresolved durable position closes."""
        if callback is not None and not callable(callback):
            raise TypeError("pending-close state check must be callable or None")
        self._pending_close_state_check = callback

    # ── Telegram ──────────────────────────────────────────────

    def set_telegram_callback(self, fn):
        self._tg_send = fn

    def _alert(self, msg: str):
        logger.warning(msg)
        if self._tg_send:
            try:
                self._tg_send(msg)
            except Exception as exc:
                logging.getLogger(__name__).debug("Suppressed optional-operation exception: %s", exc)

    def init_daily(self, equity: float):
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self.start_equity       = equity
        daily_state = self._read_daily_order_state()
        self.daily_trades = daily_state["reserved_orders"] if daily_state is not None else -1
        self.today_wins         = 0
        self.today_losses       = 0
        self.consecutive_losses = 0
        self.session_trades     = {k: 0 for k in self.session_trades}
        self.today_date         = today
        self.stop_today          = False
        self.daily_loss_lock_active = False
        self.is_paused           = False
        self.manual_pause        = False
        logger.info("Daily state reset ? equity=%.2f date=%s", equity, today)

    def check_daily_reset(self):
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if today != self.today_date:
            try:
                acct = self.gateway.get_account_info() if self.gateway else None
                eq = float(acct.get("equity")) if acct else 0.0
            except (AttributeError, TypeError, ValueError, OverflowError) as exc:
                logger.critical(
                    "[RISK GATE] Daily reset deferred; account equity unavailable: %s", exc
                )
                return False

            if not math.isfinite(eq) or eq <= 0:
                logger.critical(
                    "[RISK GATE] Daily reset deferred; valid account equity is required."
                )
                return False

            self.init_daily(eq)
            self._alert(f"New trading day started. Equity: ${eq:.2f}")
        return True

    # ── LAYER 1: Daily Drawdown Kill Switch ───────────────────

    DAILY_MAX_LOSS_USD: float = float(getattr(cfg, 'DAILY_LOSS_LIMIT_USD', 25.0))

    def is_daily_loss_limit_reached(self, current_equity: Optional[float] = None) -> bool:
        """Fail closed when the daily risk baseline or current equity is unavailable."""
        if self.stop_today or self.daily_loss_lock_active:
            return True
        if not math.isfinite(self.start_equity) or self.start_equity <= 0:
            logger.critical("[RISK GATE] Missing/invalid daily starting equity; blocking entries")
            return True

        eq = current_equity
        if eq is None:
            try:
                acct = self.gateway.get_account_info() if self.gateway else None
            except Exception as exc:
                logger.critical("[RISK GATE] Account lookup failed; blocking entries: %s", exc)
                return True
            if not acct:
                logger.critical("[RISK GATE] Account equity unavailable; blocking entries")
                return True
            eq = acct.get("equity")

        try:
            eq = float(eq)
        except (TypeError, ValueError):
            logger.critical("[RISK GATE] Account equity is not numeric; blocking entries")
            return True
        if not math.isfinite(eq) or eq <= 0:
            logger.critical("[RISK GATE] Account equity is invalid; blocking entries")
            return True

        loss_usd = self.start_equity - eq
        if loss_usd >= self.DAILY_MAX_LOSS_USD:
            self.stop_today = True
            self.daily_loss_lock_active = True
            if not self._create_lockfile():
                logger.critical("[RISK GATE] Could not persist daily-loss lock; entries remain blocked in memory")
            self._alert(
                f"🚨 [CIRCUIT BREAKER] Daily loss limit reached: -${loss_usd:.2f} >= ${self.DAILY_MAX_LOSS_USD:.2f}. "
                f"Trading halted for remainder of the day."
            )
            return True
        return False

    def check_daily_loss(self, current_equity: float) -> bool:
        """Active daily drawdown protection."""
        if self.is_daily_loss_limit_reached(current_equity):
            return False
        return True

    # ── LAYER 2: Daily Profit Target ──────────────────────────

    def check_profit_target(self, current_equity: float) -> bool:
        """Stop trading if daily profit target reached."""
        # User requested unlimited trading; profit target stop disabled.
        return True

    # ── LAYER 3: Lockfile ──────────────────────────────────────

    def _create_lockfile(self, reason: str = "daily_loss_limit") -> bool:
        data = {"locked_at": time.time(), "reason": reason}
        temp_path = LOCKFILE + ".tmp"
        try:
            os.makedirs(os.path.dirname(LOCKFILE), exist_ok=True)
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(data, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_path, LOCKFILE)
            return True
        except Exception as exc:
            logger.critical("Failed to persist %s lockfile: %s", reason, exc)
            try:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
            except OSError as exc:
                logging.getLogger(__name__).debug("Suppressed optional-operation exception: %s", exc)
            return False

    def is_locked(self) -> bool:
        if self.daily_loss_lock_active:
            return True
        if not os.path.exists(LOCKFILE):
            return False
        try:
            with open(LOCKFILE, "r") as f:
                data = json.load(f)
            if time.time() - data.get("locked_at", 0) > 86400:
                os.remove(LOCKFILE)
                self._alert("Lockfile expired — auto-unlocked")
                return False
            return True
        except Exception as exc:
            logger.critical("Risk lockfile unreadable; failing closed: %s", exc)
            return True

    def force_unlock(self):
        # Retained as a compatibility shim; risk locks cannot be cleared at runtime.
        logger.critical("[RISK GATE] force_unlock is disabled; daily risk locks require normal expiry/reset")
        return False

    def manual_stop_today(self) -> bool:
        """Persist a manual stop so a process restart cannot silently resume trading."""
        self.stop_today = True
        if not self._create_lockfile(reason="manual_stop"):
            self._alert(
                "MANUAL STOP ACTIVE IN MEMORY, BUT PERSISTENCE FAILED. "
                "Do not restart Aegis until the lockfile issue is resolved."
            )
            return False
        self._alert("MANUAL STOP PERSISTED — trading remains blocked until the risk lock expires")
        return True

    def manual_resume(self):
        # /resume may clear a temporary pause, but never a persisted risk lock.
        if self.daily_loss_lock_active or self.is_locked():
            self.stop_today = True
            self._alert("RESUME BLOCKED — a persisted risk lock is active and cannot be overridden")
            return False

        self.is_paused          = False
        self.manual_pause       = False
        self.stop_today         = False
        self.consecutive_losses = 0
        self.pause_until        = 0.0
        self._alert("SYSTEM RESUMED — pause cleared; daily risk locks remain enforced")
        return True

    # ── LAYER 4: Consecutive Loss Pause ───────────────────────

    def on_trade_close(self, pnl_usd: float, symbol: str = ""):
        """Update risk outcomes from realized net P&L in account currency (USD).

        The same net-USD series feeds CVaR, whose configured limit is also USD.
        Price points are useful diagnostics but are not a valid substitute for
        commission- and swap-adjusted realized P&L.
        """
        try:
            pnl_usd = float(pnl_usd)
        except (TypeError, ValueError, OverflowError):
            logger.error("[RISK] Invalid net P&L; skipping outcome accounting.")
            return
        if not math.isfinite(pnl_usd):
            logger.error("[RISK] Non-finite net P&L; skipping outcome accounting.")
            return

        self.recent_pnls.append(pnl_usd)
        if pnl_usd > 0:
            self.consecutive_losses = 0
            self.today_wins        += 1
        elif pnl_usd < 0:
            self.consecutive_losses += 1
            self.today_losses       += 1
            self.last_loss_time     = time.time()  # Track loss time for global cooldown
            if not self.record_symbol_stopout(symbol):
                # A failed per-symbol cooldown write must survive a process restart.
                # Reuse the existing fail-closed risk lock; if even this write fails,
                # the in-memory stop remains active and the cooldown file stays unreadable.
                self.stop_today = True
                if self._create_lockfile(reason="symbol_stopout_persistence_failed"):
                    self._alert(
                        f"[RISK GATE] Could not persist {symbol or 'UNKNOWN'} stop-out cooldown. "
                        "A persistent risk lock was written; entries remain blocked."
                    )
                else:
                    self._alert(
                        f"[RISK GATE] Could not persist {symbol or 'UNKNOWN'} stop-out cooldown "
                        "or its fail-closed risk lock. Entries remain blocked in memory; "
                        "do not restart until storage is repaired."
                    )
            if self.consecutive_losses >= cfg.MAX_CONSECUTIVE_LOSSES:
                self.is_paused = True
                self.pause_until = time.time() + cfg.COOLDOWN_AFTER_CONSEC_LOSSES
                self._alert(
                    f"⏸ PAUSE — {self.consecutive_losses} consecutive losses.\n"
                    f"Cooling down for {cfg.COOLDOWN_AFTER_CONSEC_LOSSES}s.\n"
                    f"Send /resume to override."
                )
        else:
            # Net breakeven is neutral: preserve both streak counters.
            logger.info("Breakeven close recorded; win/loss counters unchanged.")

    def check_auto_resume(self):
        if self.stop_today or self.manual_pause:
            return
        if self.is_paused and self.pause_until > 0 and time.time() >= self.pause_until:
            self.is_paused          = False
            self.consecutive_losses = 0
            self.pause_until        = 0.0
            self._alert("Auto-resumed after consecutive loss pause")

    # ── LAYER 5: Session Trade Limits ─────────────────────────

    def session_trades_ok(self, session: str) -> bool:
        limits = {
            "ASIAN":   cfg.ASIAN_MAX_TRADES,
            "LONDON":  cfg.LONDON_MAX_TRADES,
            "NY":      cfg.NY_MAX_TRADES,
            "OVERLAP": cfg.LONDON_MAX_TRADES,
        }
        return self.session_trades.get(session, 0) < limits.get(session, 10)

    def daily_trades_ok(self) -> bool:
        state = self._read_daily_order_state()
        if state is None:
            return False
        return state["reserved_orders"] < cfg.MAX_DAILY_TRADES

    # ── LAYER 6: Structural Break-Even & Partial TP Monitor ──────

    def check_breakeven(self, position, pattern_tier: str = "scalp"):
        """
        Breakeven remains disabled until separately validated.
        """
        if not cfg.BREAKEVEN_ENABLED:
            logger.info("[POSITION_MANAGEMENT] Breakeven disabled by config; no modification made")
            return False
        logger.error("[POSITION_MANAGEMENT] Breakeven requested but implementation is not enabled; refusing modification")
        return False

    # ── LAYER 7: Trailing Stop ────────────────────────────────

    def check_trailing_stop(self, position, pattern_tier: str = "scalp"):
        """
        Trailing stop remains disabled until separately validated.
        """
        if not cfg.TRAILING_STOP_ENABLED:
            logger.info("[POSITION_MANAGEMENT] Trailing stop disabled by config; no modification made")
            return False
        logger.error("[POSITION_MANAGEMENT] Trailing stop requested but implementation is not enabled; refusing modification")
        return False


    # ── LAYER 8: Time Stop ────────────────────────────────────

    def check_time_stop(self, position) -> bool:
        # Disabled to prevent closing trades at a loss per user requirements.
        return False

    # ── DYNAMIC TP ENGINE v2 — MAXIMUM PURSUIT MODE ────────────────

    def check_dynamic_tp(self, position, gateway) -> None:
        """
        DISABLED - HFT PER-TICK MODIFICATION REMOVED
        
        STEP 5 FIX: Dynamic TP modifications are removed.
        Entries now use COMPLETED candles only with initial SL/TP set at entry.
        No per-tick SL/TP modifications allowed.
        """
        return

    def clear_dynamic_tp_state(self, ticket: int):
        """Call this when a trade closes to free memory."""
        self._peak_profit_pts.pop(ticket, None)
        self._last_tp_modify.pop(ticket, None)

    # ── LAYER 9: Equity Curve Filter ──────────────────────────

    def equity_curve_ok(self) -> bool:
        # User requested unlimited trading; equity curve filter disabled.
        return True

    # ── LAYER 10: Trades Per Minute Cap ────────────────────────

    def trades_per_minute_ok(self) -> bool:
        """Check if we haven't exceeded the trades-per-minute cap."""
        now = time.time()
        # Clean old timestamps (older than 60s)
        self.trade_timestamps = [t for t in self.trade_timestamps if now - t < 60]
        max_tpm = getattr(cfg, 'MAX_TRADES_PER_MINUTE', 30)
        return len(self.trade_timestamps) < max_tpm

    # ── LAYER 11: Loss Cooldown ───────────────────────────────

    def loss_cooldown_ok(self) -> bool:
        """Check if enough time has passed since the last loss."""
        if self.last_loss_time <= 0:
            return True
        cooldown = getattr(cfg, 'COOLDOWN_AFTER_LOSS_SEC', 30)
        return (time.time() - self.last_loss_time) >= cooldown

    # ── LAYER 12: Duplicate Direction Prevention ──────────────

    def direction_ok(self, symbol: str = "", direction: str = "") -> bool:
        """Prevent same-direction re-entry within a short window."""
        if not symbol or not direction:
            return True
        last = self.last_trade_info.get(symbol)
        if not last:
            return True
        window = getattr(cfg, 'NO_DUPLICATE_DIRECTION_SEC', 60)
        if last["direction"] == direction and (time.time() - last["time"]) < window:
            return False
        return True

    # ── Master Gate ───────────────────────────────────────────

    def calculate_current_drawdown(self, current_equity: float) -> float:
        """Calculate drawdown percentage relative to starting equity."""
        if self.start_equity <= 0:
            return 0.0
        if current_equity >= self.start_equity:
            return 0.0
        return ((self.start_equity - current_equity) / self.start_equity) * 100.0

    def get_cooldown_left(self) -> float:
        """Retrieve remaining time in seconds for global cooldown."""
        try:
            # Dynamically import to avoid circular dependencies
            import json
            STREAK_FILE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data", "streak_state.json"))
            if os.path.exists(STREAK_FILE):
                with open(STREAK_FILE, "r") as f:
                    state = json.load(f)
                cooldown_until = state.get("cooldown_until")
                if cooldown_until:
                    return max(0.0, cooldown_until - time.time())
        except Exception as exc:
            logger.error("Cooldown state unavailable; blocking entries: %s", exc)
            return float("inf")
        return 0.0

    def can_trade(self, session: str = "LONDON", symbol: str = "", direction: str = "",
                  current_equity: float = 0.0, session_refresh_active: bool = False) -> bool:
        self.check_auto_resume()  # Check if we should auto-resume from pause
        if self._pending_close_state_check is not None:
            try:
                if self._pending_close_state_check() is not True:
                    logger.critical("[RISK GATE] Pending or unreadable close state; blocking entries")
                    return False
            except Exception as exc:
                logger.critical("[RISK GATE] Pending-close state check failed; blocking entries: %s", exc)
                return False
        if self.is_locked() or self.stop_today or self.manual_pause or self.is_paused:
            return False

        if self._symbol_cooldown_write_failed:
            logger.critical("[RISK GATE] Symbol cooldown persistence previously failed; blocking entries")
            return False
        if symbol:
            symbol_cooldown_left = self.symbol_stopout_cooldown_left(symbol)
            if symbol_cooldown_left is None:
                logger.critical("[RISK GATE] Symbol cooldown state unavailable; blocking entries")
                return False
            if symbol_cooldown_left > 0:
                logger.warning("[RISK GATE] %s stop-out cooldown active for %.1fs; blocking entry",
                               symbol, symbol_cooldown_left)
                return False
        elif self._read_symbol_cooldowns() is None:
            # A caller without symbol context may not bypass a corrupt global
            # cooldown state; entry paths should provide their concrete symbol.
            logger.critical("[RISK GATE] Symbol cooldown state unavailable; blocking entries")
            return False

        try:
            current_equity = float(current_equity)
        except (TypeError, ValueError):
            logger.critical("[RISK GATE] Current equity is unavailable; blocking entries")
            return False
        if (not math.isfinite(current_equity) or current_equity <= 0
                or not math.isfinite(self.start_equity) or self.start_equity <= 0):
            logger.critical("[RISK GATE] Valid current equity and daily baseline are required; blocking entries")
            return False

        # Enforce hard daily-loss, daily-trade, and session-trade limits here,
        # not only in upstream callers.
        if self.is_daily_loss_limit_reached(current_equity):
            return False
        if not self.daily_trades_ok() or not self.session_trades_ok(session):
            return False
        
        # Enforce 45-minute session refresh block
        if session_refresh_active:
            return False

        # Enforce Drawdown Protection blocks (drawdown > 4% blocks entries)
        if current_equity > 0.0:
            dd = self.calculate_current_drawdown(current_equity)
            if dd >= cfg.DD_BLOCK_NEW_PCT:
                return False

        # Enforce global trade cooldown
        if self.get_cooldown_left() > 0:
            return False

        # Re-enable trades-per-minute and loss cooldown checks
        if not self.trades_per_minute_ok():
            return False
        if not self.loss_cooldown_ok():
            return False
        if symbol and direction and not self.direction_ok(symbol, direction):
            return False

        # ── MODULE 4: Layer 13 — CVaR Daily Tail-Loss Guard ─────────────
        # Blocks new entries when rolling tail loss exceeds CVAR_DAILY_LIMIT_USD.
        # Alert fires once per session to avoid flooding Telegram.
        try:
            from config.quant_x_config import QX
            if QX.flag("cvar_risk"):
                _cvar_limit = getattr(cfg, "CVAR_DAILY_LIMIT_USD", 50.0)
                _cvar_val   = self.cvar_estimate()
                if _cvar_val < 0 and abs(_cvar_val) > _cvar_limit:
                    if not self._cvar_alert_sent:
                        self._alert(
                            f"🛑 <b>[CVAR GUARD]</b> Daily tail loss CVaR={_cvar_val:.2f} "
                            f"exceeds limit ${_cvar_limit:.2f}. New entries blocked."
                        )
                        self._cvar_alert_sent = True
                    logger.warning(
                        "[CVAR GUARD] CVaR=%.2f > limit %.2f — blocking entry",
                        _cvar_val, _cvar_limit
                    )
                    return False
                elif _cvar_val >= 0 or abs(_cvar_val) <= _cvar_limit:
                    self._cvar_alert_sent = False  # Reset alert when guard clears
        except Exception as _cvar_ex:
            logger.debug("[CVAR GUARD] Check failed (non-fatal): %s", _cvar_ex)

        return True

    def on_trade_open(self, session: str, ticket: int, direction: str = "", symbol: str = ""):
        # The durable daily order count was reserved before MT5 order_send.
        # This callback tracks filled positions and session statistics only.
        self.session_trades[session] = self.session_trades.get(session, 0) + 1
        self.open_trade_times[ticket] = time.time()
        self.trade_timestamps.append(time.time())
        # Track last trade direction per symbol
        if symbol and direction:
            self.last_trade_info[symbol] = {"direction": direction, "time": time.time()}

    def override_lot(self, lot: float):
        self.lot_override = lot
        logger.info(f"Lot size override set to {lot}")

    # ── QUANT X Extensions (non-destructive) ────────────────────

    def calculate_position_size(
        self,
        symbol: str,
        sl_points: float,
        equity: float = 0.0,
        risk_pct: float = 0.01,
        fixed_risk_usd: float = 0.0
    ) -> float:
        """
        Computes a target-risk lot size subject to symbol/global hard caps.
        Formula: Lot = Target_Dollar_Risk / (SL_points * Point_Value_Per_Lot)

        When a configured volume cap binds, realized risk intentionally falls
        below the target; the sizing function never raises volume above the cap.

        Args:
            symbol: Trading symbol (e.g. "XAUUSD")
            sl_points: Stop Loss distance in points (e.g. 150 to 500)
            equity: Account equity (if 0.0, fetches from gateway or start_equity)
            risk_pct: Target risk fraction of equity (default 0.01 = 1%)
            fixed_risk_usd: If > 0, overrides risk_pct to use a fixed dollar risk

        Returns:
            Lot size rounded to 2 decimal places, clamped between min_lot and max_lot.
        """
        sym_cfg = cfg.get_symbol_config(symbol)
        min_lot = float(sym_cfg.get("min_lot", 0.01))
        max_lot = min(
            float(sym_cfg.get("max_lot", getattr(cfg, "MAX_LOT", 1.0))),
            float(getattr(cfg, "MAX_LOT", 1.0)),
        )
        if min_lot <= 0 or max_lot < min_lot:
            logger.error("[RISK] Invalid configured lot bounds for %s; rejecting size", symbol)
            return 0.0

        try:
            requested_override = float(getattr(self, "lot_override", 0.0) or 0.0)
        except (TypeError, ValueError, OverflowError):
            return 0.0
        if not math.isfinite(requested_override):
            return 0.0
        if requested_override > 0.0:
            capped_override = round(max(min_lot, min(max_lot, requested_override)), 2)
            if capped_override != requested_override:
                logger.warning(
                    "[RISK] Manual lot override %.4f capped to %.2f for %s",
                    requested_override, capped_override, symbol,
                )
            return capped_override

        if equity <= 0.0:
            if self.gateway:
                try:
                    acct = self.gateway.get_account_info()
                    equity = acct.get("equity", 0.0) if acct else 0.0
                except Exception:
                    equity = 0.0
            if equity <= 0.0:
                equity = getattr(self, "start_equity", 1000.0)
            if equity <= 0.0:
                equity = 1000.0

        target_usd = fixed_risk_usd if fixed_risk_usd > 0.0 else (equity * risk_pct)
        
        # Point value per 1.0 lot ($ per point for 1.0 lot)
        # XAUUSD: 1 point ($0.01 price move) = $1.00 per 1.0 lot ($0.01 per 0.01 lot)
        point_val = 1.0

        if sl_points <= 0 or point_val <= 0:
            return min_lot

        raw_lot = target_usd / (sl_points * point_val)
        # Floor round to 2 decimal places to ensure actual risk never exceeds target_usd due to rounding
        floored_lot = math.floor(raw_lot * 100.0) / 100.0
        clamped_lot = round(max(min_lot, min(max_lot, floored_lot)), 2)
        return clamped_lot

    def volatility_scaled_lot(self, symbol: str, current_atr: float, base_lot: float, sl_points: float = 0.0) -> float:
        """
        Computes volatility-scaled position sizing targeting constant $-risk.
        If sl_points > 0, uses SL points directly; otherwise uses ATR-derived points.
        """
        try:
            from config.quant_x_config import QX
            if sl_points > 0.0:
                return self.calculate_position_size(symbol=symbol, sl_points=sl_points)

            if not QX.flag("volatility_scaled_lot") or current_atr <= 0:
                return base_lot

            acct = self.gateway.get_account_info() if self.gateway else None
            equity = acct.get("equity", 0.0) if (acct and "equity" in acct) else getattr(self, "start_equity", 1000.0)

            point = 0.01 if "XAU" in symbol.upper() else 0.00001
            atr_pts = current_atr / point if point > 0 else current_atr

            return self.calculate_position_size(symbol=symbol, sl_points=atr_pts, equity=equity)
        except Exception as e:
            logger.warning(f"Failed to calculate volatility scaled lot: {e}")
            return base_lot


    def check_cost_adjusted_edge(self, symbol: str, tp_pts: int, sl_pts: int, spread_pts: float, win_prob: float = None) -> dict:
        """
        Issue 3 Fix: Cost & Spread-Adjusted Expected Value (EV) Gate.
        
        Calculates round-trip transaction cost (spread + commission) and checks:
        1. TP distance >= 3.0 * round_trip_cost (clears cost by 3x margin)
        2. Expected Value (EV) after round-trip cost is strictly > 0.0

        Args:
            symbol: Trading symbol ("XAUUSD", "EURUSD", etc.)
            tp_pts: Planned TP distance in points
            sl_pts: Planned SL distance in points
            spread_pts: Current market spread in points
            win_prob: Win probability (if None, dynamically fetches rolling win rate from DB)

        Returns:
            {"approved": bool, "ev_usd": float, "cost_pts": float, "min_tp_required": int, "rejection_reason": str}
        """
        if win_prob is None or win_prob <= 0.0:
            try:
                from modules.performance import get_rolling_win_rate
                win_prob = get_rolling_win_rate(last_n=20, default=0.55)
            except Exception:
                win_prob = 0.55

        is_gold = "XAU" in symbol.upper() or "GOLD" in symbol.upper()
        # Estimated commission in points (Exness/RoboForex cent/standard: ~$0.05-$0.10 per 0.01 lot on Gold = 5-10 points)
        commission_pts = 10.0 if is_gold else 4.0
        round_trip_cost_pts = max(1.0, spread_pts + commission_pts)

        # Mandatory TP floor: TP must be at least 3x round-trip cost
        min_tp_required = int(math.ceil(round_trip_cost_pts * 3.0))

        # EV Calculation (in points):
        # EV = (Win_Prob * (TP - Cost)) - ((1 - Win_Prob) * (SL + Cost))
        net_win_pts  = tp_pts - round_trip_cost_pts
        net_loss_pts = sl_pts + round_trip_cost_pts
        ev_pts       = (win_prob * net_win_pts) - ((1.0 - win_prob) * net_loss_pts)

        # Dollar EV conversion for 0.01 lot
        point_val = 0.01 if is_gold else 0.0001
        ev_usd    = ev_pts * point_val

        approved = True
        rejection_reason = ""

        if tp_pts < min_tp_required:
            approved = False
            rejection_reason = (
                f"TP distance ({tp_pts}pts) < 3.0x round-trip cost ({round_trip_cost_pts:.1f}pts -> min TP {min_tp_required}pts required). "
                f"Risk of $0.00 close on TP hit."
            )
        elif ev_pts <= 0.0:
            approved = False
            rejection_reason = (
                f"Negative cost-adjusted EV ({ev_pts:.1f}pts / ${ev_usd:.2f}). "
                f"Spread ({spread_pts:.0f}pts) + Commission ({commission_pts:.0f}pts) eats edge."
            )

        logger.info(
            f"[COST CHECK] {symbol} TP:{tp_pts}pts SL:{sl_pts}pts Spread:{spread_pts:.0f}pts "
            f"Cost:{round_trip_cost_pts:.1f}pts minTP:{min_tp_required}pts EV:{ev_pts:.1f}pts (${ev_usd:.2f}) "
            f"Approved:{approved} {rejection_reason}"
        )

        return {
            "approved": approved,
            "ev_pts": round(ev_pts, 2),
            "ev_usd": round(ev_usd, 3),
            "cost_pts": round(round_trip_cost_pts, 1),
            "min_tp_required": min_tp_required,
            "rejection_reason": rejection_reason
        }

    def atr_scaled_sl_tp(self, symbol: str, atr_pts: float, confidence: int = 50, spread_pts: float = 20.0) -> dict:
        """
        Returns ATR-regime-aware SL and TP distances in points (Phase 2).
        SL = clamp(ATR(14) * k, 150, 400) points.
        Scalp TP floor = 350 to 600 points to clear broker spread drag (Issue 3 Fix).

        Args:
            symbol:     Trading symbol (e.g. "XAUUSD")
            atr_pts:    Current ATR in points (pass 0.0 to use safe defaults)
            confidence: Brain confidence score — higher confidence extends TP slightly
            spread_pts: Current spread in points to enforce cost clearance

        Returns:
            {"sl_pts": int, "tp_pts": int, "rr_ratio": float, "regime": str}
        """
        is_gold = ("XAU" in symbol.upper())
        commission_pts = 10.0 if is_gold else 4.0
        round_trip_cost = max(1.0, spread_pts + commission_pts)

        if is_gold:
            sl_floor = 150  # 150 pts ($1.50 Gold move) - sits outside 1-minute noise
            sl_cap   = 400  # 400 pts ($4.00 Gold move)
            # Ensure TP floor clears round-trip cost by at least 3x
            tp_floor = max(390, int(math.ceil(round_trip_cost * 3.0)))
            tp_cap   = 600  # 600 pts ($6.00 Gold move max scalp target)

            k_multiplier = 1.8  # k tuned against Phase 0 MAE data
            if atr_pts > 0:
                raw_sl = atr_pts * k_multiplier
                sl = int(max(sl_floor, min(sl_cap, raw_sl)))
                
                # Scalp R:R ratio = 2.0x to 2.5x depending on confidence
                rr_target = 2.0 if confidence < 70 else 2.5
                raw_tp = sl * rr_target
                tp = int(max(tp_floor, min(tp_cap, raw_tp)))
                regime = "atr_scaled"
            else:
                regime = "default_safe"
                sl = sl_floor  # 150 pts
                tp = max(tp_floor, sl_floor * 2)  # 390 pts (>= 2.6R)

            if confidence >= 70:
                tp = min(tp_cap, tp + 50)

        else:
            sl_floor = 40
            sl_cap   = 120
            tp_floor = max(80, int(math.ceil(round_trip_cost * 3.0)))
            tp_cap   = 200

            if atr_pts > 0:
                regime = "atr_scaled"
                sl = int(max(sl_floor, min(sl_cap, atr_pts * 1.5)))
                tp = int(max(tp_floor, min(tp_cap, sl * 2.0)))
            else:
                regime = "default"
                sl = sl_floor
                tp = max(tp_floor, sl_floor * 2)

        # Hard guarantees: TP must clear 2.0x SL and 3x cost
        sl = max(sl, sl_floor)
        tp = max(tp, max(int(sl * 2.0), int(math.ceil(round_trip_cost * 3.0))))
        rr = round(tp / sl, 2) if sl > 0 else 0.0

        logger.debug(
            "[RiskMgr] atr_scaled_sl_tp %s atr=%.1fpts regime=%s sl=%dpts tp=%dpts rr=%.2f spread=%.0fpts",
            symbol, atr_pts, regime, sl, tp, rr, spread_pts
        )
        return {"sl_pts": sl, "tp_pts": tp, "rr_ratio": rr, "regime": regime}

    def dual_tier_sl_tp(
        self,
        symbol: str,
        tier: str,                  # "scalp" or "pro_trend"
        direction: str,             # "BUY" or "SELL"
        entry_price: float,
        invalidation_level: float,
        atr_pts: float = 0.0,
        point: float = 0.01
    ) -> dict:
        """
        SECTION 3 — DUAL-TIER SL/TP ENGINE (extends ATR-scaled plan)
        
        Tier Scalp (small pattern):
          - SL: 150-200 pts, or beyond invalidation_level (whichever wider)
          - TP: 350-600 pts
          - Min R:R: >= 2.0
          
        Tier Pro Trend (big pattern continuation):
          - SL: 300-500 pts, or beyond invalidation_level (whichever wider)
          - TP: 1000-2500 pts
          - Min R:R: >= 3.0
          
        Rules:
          - SL is never tighter than structural invalidation level.
          - If computed R:R < min_rr, reject the trade (approved=False). Do NOT shrink SL to force R:R.
        """
        is_gold = ("XAU" in symbol.upper())
        pt = point if point > 0 else (0.01 if is_gold else 0.00001)

        # Calculate structural SL in points
        structural_sl_pts = 0
        if invalidation_level > 0 and entry_price > 0:
            if direction.upper() in ("BUY", "BULLISH"):
                structural_sl_pts = int(math.ceil((entry_price - invalidation_level) / pt))
            elif direction.upper() in ("SELL", "BEARISH"):
                structural_sl_pts = int(math.ceil((invalidation_level - entry_price) / pt))

        structural_sl_pts = max(0, structural_sl_pts)

        if tier.lower() == "scalp":
            sl_floor, sl_cap = 150, 200
            tp_floor, tp_cap = 390, 600
            min_rr = 2.0
        else:  # pro_trend
            sl_floor, sl_cap = 300, 500
            tp_floor, tp_cap = 1000, 2500
            min_rr = 3.0

        if not is_gold:
            sl_floor = int(sl_floor * 0.2)
            sl_cap   = int(sl_cap * 0.2)
            tp_floor = int(tp_floor * 0.2)
            tp_cap   = int(tp_cap * 0.2)

        # SL determination: wider of floor or structural SL
        raw_sl = max(sl_floor, structural_sl_pts)
        if atr_pts > 0:
            raw_sl = max(raw_sl, int(atr_pts * 1.5))
            
        sl_pts = max(structural_sl_pts, min(sl_cap, raw_sl)) if structural_sl_pts <= sl_cap else structural_sl_pts

        # TP determination: target based on min_rr with room up to tp_cap
        target_tp = int(sl_pts * min_rr)
        tp_pts = max(tp_floor, min(tp_cap, target_tp))

        computed_rr = round(tp_pts / sl_pts, 2) if sl_pts > 0 else 0.0

        approved = True
        rejection_reason = ""

        if computed_rr < min_rr:
            approved = False
            rejection_reason = f"Computed R:R ({computed_rr:.2f}) is below tier '{tier}' minimum ({min_rr:.1f})"

        logger.info(
            f"[RiskMgr] Dual-Tier SL/TP ({tier}): {symbol} {direction} entry={entry_price:.2f} "
            f"inval={invalidation_level:.2f} -> SL:{sl_pts}pts TP:{tp_pts}pts RR:{computed_rr} "
            f"approved={approved} {rejection_reason}"
        )

        return {
            "approved": approved,
            "sl_pts": sl_pts,
            "tp_pts": tp_pts,
            "rr_ratio": computed_rr,
            "tier": tier,
            "rejection_reason": rejection_reason,
            "min_rr": min_rr
        }

    def validate_directional_sl_tp(self, symbol: str, direction: str, entry_price: float, sl_price: float, tp_price: float) -> dict:
        """
        Directional SL/TP Validation Guard:
        Ensures BUY orders strictly have SL < entry_price and TP > entry_price.
        Ensures SELL orders strictly have SL > entry_price and TP < entry_price.
        """
        if not direction or entry_price <= 0.0:
            return {"approved": True, "rejection_reason": ""}
        
        dir_norm = direction.upper().strip()
        is_buy = dir_norm in ("BUY", "BULLISH")
        is_sell = dir_norm in ("SELL", "BEARISH")
        
        if is_buy:
            if sl_price > 0.0 and sl_price >= entry_price:
                return {
                    "approved": False,
                    "rejection_reason": f"BUY SL Violation: SL ({sl_price:.5f}) >= Entry ({entry_price:.5f})"
                }
            if tp_price > 0.0 and tp_price <= entry_price:
                return {
                    "approved": False,
                    "rejection_reason": f"BUY TP Violation: TP ({tp_price:.5f}) <= Entry ({entry_price:.5f})"
                }
        elif is_sell:
            if sl_price > 0.0 and sl_price <= entry_price:
                return {
                    "approved": False,
                    "rejection_reason": f"SELL SL Violation: SL ({sl_price:.5f}) <= Entry ({entry_price:.5f})"
                }
            if tp_price > 0.0 and tp_price >= entry_price:
                return {
                    "approved": False,
                    "rejection_reason": f"SELL TP Violation: TP ({tp_price:.5f}) >= Entry ({entry_price:.5f})"
                }
                
        return {"approved": True, "rejection_reason": ""}




    def cvar_estimate(self, alpha: float = 0.05) -> float:
        """
        Calculates Conditional Value at Risk (Expected Shortfall) at alpha level
        over the rolling recent P&L history.
        """
        if len(self.recent_pnls) < 5:
            return 0.0
        try:
            pnls = sorted(list(self.recent_pnls))
            cutoff = int(len(pnls) * alpha)
            cutoff = max(1, cutoff)
            tail_pnls = pnls[:cutoff]
            return round(sum(tail_pnls) / len(tail_pnls), 2)
        except Exception:
            return 0.0

    def margin_buffer_check(self, account: dict) -> bool:
        """
        Verifies if current margin level is above the safety margin threshold.
        """
        try:
            from config.quant_x_config import QX
            if not QX.flag("margin_buffer_check"):
                return True
            
            margin_level = account.get("margin_level", 0.0)
            # Standard MT5 margin level is in percentage (e.g. 500 = 500%)
            # If margin level goes below margin_buffer_pct (e.g. 200%), block trades
            buffer_pct = float(QX.get("margin_buffer_pct") or 0.20) * 1000.0  # 200% default
            
            if 0.0 < margin_level < buffer_pct:
                logger.warning(f"[RISK] Margin level {margin_level:.1f}% below buffer limit {buffer_pct:.1f}%")
                return False
        except Exception as e:
            logger.warning(f"Margin buffer check error: {e}")
        return True

    def volatility_circuit_breaker(self, symbol: str, current_atr: float, baseline_atr: float) -> bool:
        """
        Auto-pauses entries if volatility exceeds the historical average by a set multiplier.
        """
        try:
            from config.quant_x_config import QX
            if not QX.flag("volatility_circuit_breaker"):
                return False
            
            mult = float(QX.get("circuit_breaker_atr_multiple") or 3.0)
            if baseline_atr > 0 and current_atr > baseline_atr * mult:
                logger.warning(f"[CIRCUIT BREAKER] {symbol} ATR ({current_atr:.5f}) exceeded baseline x{mult} ({baseline_atr:.5f})")
                return True
        except Exception as e:
            logger.warning(f"Circuit breaker check error: {e}")
        return False

    def correlation_exposure_check(self, symbol: str, direction: str) -> bool:
        """
        Detects and blocks stacked same-direction exposure across concurrent positions.
        """
        try:
            # Check active open positions in gateway
            positions = self.gateway.get_open_positions()
            if not positions:
                return True
            
            same_dir_count = 0
            for pos in positions:
                pos_dir = "BUY" if pos.type == 0 else "SELL"
                if pos.symbol == symbol and pos_dir == direction:
                    same_dir_count += 1
            
            # If we already have 2 positions in same direction, block additional
            if same_dir_count >= 2:
                logger.warning(f"[RISK] Correlation limit hit: {same_dir_count} positions of {symbol} in direction {direction}")
                return False
        except Exception as e:
            logger.warning(f"Correlation exposure check error: {e}")
        return True

    # ── Helpers ───────────────────────────────────────────────

    def _position_profit_pts(self, position) -> float:
        info = self.gateway.symbols_data.get(position.symbol)
        if not info or info["point"] <= 0:
            return 0.0
        if position.type == 0:  # BUY
            return (position.price_current - position.price_open) / info["point"]
        return (position.price_open - position.price_current) / info["point"]

    def get_status_report(self, current_equity: float) -> str:
        profit = current_equity - self.start_equity
        sign   = "+" if profit >= 0 else ""
        status = "ACTIVE"
        if self.is_locked():   status = "LOCKED"
        elif self.stop_today:  status = "STOPPED"
        elif self.is_paused:   status = "PAUSED"

        cvar = self.cvar_estimate()

        return (
            f"SYSTEM STATUS\n"
            f"Status    : {status}\n"
            f"Equity    : ${current_equity:.2f}\n"
            f"PnL Today : {sign}${profit:.2f} / target ${cfg.DAILY_PROFIT_TARGET}\n"
            f"Trades    : {self.daily_trades} ({self.today_wins}W/{self.today_losses}L)\n"
            f"Consec L  : {self.consecutive_losses}/{cfg.MAX_CONSECUTIVE_LOSSES}\n"
            f"CVaR (5%) : ${cvar:.2f}\n"
        )

    def kelly_lot_compute(
        self,
        symbol: str,
        sl_pts: float,
        base_lot: float,
    ) -> float:
        """
        Compute position size via fractional Kelly if the flag is on.
        Returns base_lot unchanged if:
          - kelly_sizing flag is off
          - kelly_sizer returns 0.0 (negative edge / insufficient data)
          - any exception occurs

        Updates self._kelly_lot_last and self._kelly_hard_cap_active.
        """
        try:
            from config.quant_x_config import QX
            if not QX.flag("kelly_sizing"):
                return base_lot

            acct = self.gateway.get_account_info()
            equity = acct["equity"] if acct else self.start_equity
            if equity <= 0:
                return base_lot

            sym_cfg   = cfg.get_symbol_config(symbol)
            pip_value = sym_cfg.get("pip_value_per_lot", 1.0)

            # Dollar risk per 1.0 lot at the current SL distance
            risk_per_lot = sl_pts * pip_value
            if risk_per_lot <= 0:
                return base_lot

            from brain.kelly_sizer import compute_kelly_lot
            kelly_lot, meta = compute_kelly_lot(
                equity=equity,
                risk_per_lot=risk_per_lot,
                rolling_n=getattr(cfg, "KELLY_ROLLING_N", 100),
                kelly_fraction=getattr(cfg, "KELLY_FRACTION", 0.25),
                max_lot_cap=sym_cfg.get("max_lot", base_lot),
                max_risk_pct=getattr(cfg, "KELLY_MAX_RISK_PCT", 0.02),
            )

            if kelly_lot <= 0:
                logger.debug(
                    "[KELLY] Negative edge or insufficient data — using base_lot=%.2f",
                    base_lot
                )
                return base_lot

            self._kelly_lot_last        = kelly_lot
            self._kelly_hard_cap_active = meta.get("hard_cap_active", False)
            logger.info(
                "[KELLY] %s sl=%.0fpts risk_per_lot=$%.2f blended_wr=%.1f%% "
                "→ kelly=%.2f (hard_cap=%s)",
                symbol, sl_pts, risk_per_lot,
                (meta.get("blended_win_rate") or 0) * 100,
                kelly_lot,
                "ACTIVE" if self._kelly_hard_cap_active else "inactive",
            )
            return kelly_lot

        except Exception as exc:
            logger.error("[KELLY] kelly_lot_compute error: %s ? using base_lot", exc)
            return base_lot

    def get_status_dict(self) -> dict:
        return {
            "daily_trades":         self.daily_trades,
            "session_trades":       dict(self.session_trades),
            "consecutive_losses":   self.consecutive_losses,
            "is_paused":            self.is_paused,
            "manual_pause":         self.manual_pause,
            "is_locked":            self.is_locked(),
            "stop_today":           self.stop_today,
            "today_wins":           self.today_wins,
            "today_losses":         self.today_losses,
            "start_equity":         self.start_equity,
            "cvar":                 self.cvar_estimate(),
            # Module 4 additions
            "kelly_lot":            self._kelly_lot_last,
            "kelly_hard_cap_active": self._kelly_hard_cap_active,
        }

