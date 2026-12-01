"""AEGIS QUANT AI — RiskManager (directive Sections 13, 33-34).

Independent fail-closed risk engine. Invalid or missing market/risk inputs
must block a candidate; model confidence never overrides these checks.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timezone
from typing import Dict, List, Optional

from quant_ai.predictions import RiskDecision
from quant_ai.risk.position_sizer import PositionSizer, kelly_from_history

logger = logging.getLogger("quant_ai.risk.engine")


class RiskManager:
    def __init__(self, config):
        self.cfg = config
        self.sizer = PositionSizer(config.sizing_method)
        self.start_equity: float = 0.0
        self.day_id: str = ""
        self.daily_pnl: float = 0.0
        self.daily_trades: int = 0
        self.consecutive_losses: int = 0
        self.history_equity: float = 0.0
        self.pnl_history: List[float] = []

    @staticmethod
    def _finite(value) -> bool:
        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            return False

    def _blocked(self, reason: str, checks: Optional[Dict[str, dict]] = None) -> RiskDecision:
        details = checks or {}
        details["input_validation"] = {"ok": False, "reason": reason}
        return RiskDecision(allowed=False, reason=reason, checks=details)

    # ── daily state ────────────────────────────────────────────────────
    def roll_daily(self, equity: float) -> None:
        if not self._finite(equity) or float(equity) <= 0:
            return
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if today != self.day_id:
            self.day_id = today
            self.daily_pnl = 0.0
            self.daily_trades = 0

    def on_trade_result(self, pnl: float) -> None:
        if not self._finite(pnl):
            logger.error("Ignoring invalid trade PnL; risk state is unchanged")
            return
        pnl = float(pnl)
        self.daily_pnl += pnl
        self.daily_trades += 1
        self.consecutive_losses = 0 if pnl > 0 else self.consecutive_losses + 1
        self.pnl_history.append(pnl)

    def kelly_stats(self):
        if len(self.pnl_history) >= 10:
            return kelly_from_history(self.pnl_history)
        return None

    def evaluate(self, *, symbol: str, direction: str, equity: float,
                 spread_pts: float, point: float = 0.00001,
                 point_value_per_lot: float = 1.0,
                 atr_points: float = 0.0, vol_ratio: float = 1.0,
                 vol_percentile: float = 0.5, session: str = "LONDON",
                 sl_points: int = 0, min_sl: int = 10, max_sl: int = 400,
                 tp_points: int = 0, min_tp: int = 0,
                 margin_free: Optional[float] = None,
                 margin_per_lot: Optional[float] = None,
                 open_positions_value: float = 0.0) -> RiskDecision:
        # Validate all inputs used to calculate a trade. In particular, a
        # missing spread (0) is NOT interpreted as a free/zero-cost market.
        numeric = {
            "equity": equity, "spread_pts": spread_pts, "point": point,
            "point_value_per_lot": point_value_per_lot,
            "atr_points": atr_points, "vol_ratio": vol_ratio,
            "vol_percentile": vol_percentile, "sl_points": sl_points,
            "min_sl": min_sl, "max_sl": max_sl, "tp_points": tp_points,
            "min_tp": min_tp, "open_positions_value": open_positions_value,
            "risk_per_trade": getattr(self.cfg, "risk_per_trade", None),
            "max_daily_loss": getattr(self.cfg, "max_daily_loss", None),
            "max_drawdown": getattr(self.cfg, "max_drawdown", None),
            "max_exposure_pct": getattr(self.cfg, "max_exposure_pct", None),
            "max_spread_mult": getattr(self.cfg, "max_spread_mult", None),
            "kelly_fraction": getattr(self.cfg, "kelly_fraction", None),
        }
        invalid = [name for name, value in numeric.items() if not self._finite(value)]
        if invalid:
            return self._blocked("non-finite or missing input: " + ", ".join(invalid))
        if float(equity) <= 0 or float(spread_pts) <= 0 or float(point) <= 0:
            return self._blocked("equity, observed spread, and point must be positive")
        if float(point_value_per_lot) <= 0 or float(vol_ratio) <= 0:
            return self._blocked("point value and volatility ratio must be positive")
        if float(atr_points) < 0 or float(open_positions_value) < 0:
            return self._blocked("ATR and open exposure cannot be negative")
        if not 0 <= float(vol_percentile) <= 1:
            return self._blocked("volatility percentile must be in [0, 1]")
        if direction not in ("UP", "DOWN", "BUY", "SELL"):
            return self._blocked("direction must be UP, DOWN, BUY, or SELL")
        if not (0 < float(self.cfg.risk_per_trade) <= 1
                and 0 <= float(self.cfg.max_daily_loss) <= 1
                and 0 <= float(self.cfg.max_drawdown) <= 1
                and 0 <= float(self.cfg.max_exposure_pct) <= 1
                and float(self.cfg.max_spread_mult) > 0
                and 0 <= float(self.cfg.kelly_fraction) <= 1):
            return self._blocked("risk configuration is outside safe numeric bounds")
        if int(min_sl) <= 0 or int(max_sl) < int(min_sl) or int(sl_points) <= 0:
            return self._blocked("stop-loss bounds and requested stop must be positive and ordered")
        if int(tp_points) < int(min_tp) or int(tp_points) < 0 or int(min_tp) < 0:
            return self._blocked("take-profit is below its configured minimum")
        if margin_free is not None or margin_per_lot is not None:
            if margin_free is None or margin_per_lot is None:
                return self._blocked("margin inputs must be supplied together")
            if (not self._finite(margin_free) or not self._finite(margin_per_lot)
                    or float(margin_free) < 0 or float(margin_per_lot) <= 0):
                return self._blocked("margin inputs are invalid")

        checks: Dict[str, dict] = {}
        allowed = True

        # ── 2. daily loss limit ────────────────────────────────────────
        limit_daily = self.cfg.max_daily_loss * equity
        ok = self._finite(self.daily_pnl) and self.daily_pnl >= -limit_daily
        checks["daily_loss"] = {"ok": ok, "daily_pnl": round(self.daily_pnl, 2),
                                "limit": round(-limit_daily, 2)}
        allowed &= ok

        # ── 3. drawdown limit ──────────────────────────────────────────
        self.history_equity = max(self.history_equity, equity)
        dd = (self.history_equity - equity) / max(self.history_equity, 1.0)
        ok = self._finite(dd) and dd <= self.cfg.max_drawdown
        checks["drawdown"] = {"ok": ok, "drawdown_pct": round(dd, 4)}
        allowed &= ok

        # ── 4. consecutive-loss protection ─────────────────────────────
        ok = self.consecutive_losses < self.cfg.max_consecutive_losses
        checks["consecutive_losses"] = {"ok": ok, "count": self.consecutive_losses}
        allowed &= ok

        # ── 5. spread filter ───────────────────────────────────────────
        lim_spread = self.spread_limit(symbol)
        ok = self._finite(lim_spread) and 0 < spread_pts <= lim_spread
        checks["spread"] = {"ok": ok, "spread_pts": spread_pts, "limit": lim_spread}
        allowed &= ok

        # ── 6. volatility filter (fail-safe: extreme vol blocks) ───────
        ok = vol_percentile <= 0.95
        checks["volatility"] = {"ok": ok, "vol_percentile": round(vol_percentile, 3)}
        allowed &= ok

        # ── 7. session filter ─────────────────────────────────────────
        ok = session in ("ASIAN", "LONDON", "NY", "OVERLAP", "LATE_NY") if self.cfg.session_filter else True
        checks["session"] = {"ok": ok, "session": session}
        allowed &= ok

        # ── 8. SL/TP bound sanity ──────────────────────────────────────
        sl_pts = int(sl_points)
        ok_sl = min_sl <= sl_pts <= max_sl and tp_points >= min_tp
        checks["sl_tp_bounds"] = {"ok": ok_sl, "sl": sl_pts, "tp": tp_points}
        allowed &= ok_sl

        # ── 9. margin check ────────────────────────────────────────────
        if margin_per_lot is not None and margin_free is not None:
            req = self._size(equity=equity, sl_pts=sl_pts,
                             point_value_per_lot=point_value_per_lot,
                             atr_points=atr_points, vol_ratio=vol_ratio)
            req_margin = req * margin_per_lot
            ok = req > 0 and margin_free >= req_margin
            checks["margin"] = {"ok": ok, "required": round(req_margin, 2),
                                "free": round(margin_free, 2)}
            allowed &= ok
        else:
            checks["margin"] = {"ok": True, "status": "not_supplied"}

        # ── 10. exposure ───────────────────────────────────────────────
        ok = open_positions_value <= self.cfg.max_exposure_pct * equity
        checks["exposure"] = {"ok": ok, "open_value": round(open_positions_value, 2)}
        allowed &= ok

        if not allowed:
            return RiskDecision(allowed=False, reason="; ".join(
                f"{k}" for k, v in checks.items() if not v.get("ok")),
                checks=checks)

        lot = self._size(equity=equity, sl_pts=sl_pts,
                         point_value_per_lot=point_value_per_lot,
                         atr_points=atr_points, vol_ratio=vol_ratio)
        if not self._finite(lot) or lot <= 0:
            return self._blocked("minimum broker lot would exceed the configured risk budget", checks)
        risk_score = self.cfg.risk_per_trade * (1.0 + vol_ratio) / 2.0
        return RiskDecision(allowed=True, lot_size=lot, sl_points=sl_pts,
                            tp_points=tp_points, risk_score=round(risk_score, 6),
                            checks=checks)

    # ── helpers ────────────────────────────────────────────────────────
    def _size(self, *, equity, sl_pts, point_value_per_lot, atr_points, vol_ratio):
        return self.sizer.size(equity=equity, risk_per_trade=self.cfg.risk_per_trade,
                               sl_points=sl_pts,
                               point_value_per_lot=point_value_per_lot,
                               atr_points=atr_points,
                               vol_ratio=vol_ratio, kelly=self.kelly_stats(),
                               kelly_frac=self.cfg.kelly_fraction)

    def spread_limit(self, symbol: str) -> float:
        limits = {"EURUSD": 12.0, "XAUUSD": 60.0, "GOLD": 60.0}
        base = next((v for k, v in limits.items() if k.upper() in symbol.upper()), 40.0)
        return base * self.cfg.max_spread_mult
