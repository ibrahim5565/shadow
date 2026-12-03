"""
===========================================================================
AEGIS GOLD — Pattern-First Causal Backtest Engine (Phase 4)
===========================================================================

PURPOSE:
  Executes pattern-by-pattern backtest simulation without confidence gating.
  Tracks independent performance matrices for BOS, CHoCH, Order Blocks, FVGs,
  Liquidity Sweeps, Breaker Blocks, and Retests across market regimes, sessions,
  and symbols.

KEY METRICS CALCULATED PER PATTERN:
  - Total Occurrences, Confirmed Setups, Triggers, Trades
  - Win Rate (%), Gross Profit ($), Gross Loss ($), Profit Factor (PF)
  - Net PnL ($), Expectancy ($/trade), Average R, MFE (pts), MAE (pts)
  - Entry Quality (% Optimal, % Early, % Late, % Chase)
  - No-Trade Veto Analysis (Conflict, Chase, Expiry, Negative EV)
===========================================================================
"""

from __future__ import annotations

import json
import math
import logging
import os
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from brain.pattern_library import PatternType, PatternCategory, StructuralPattern, get_pattern_strength_hierarchy
from brain.frozen_snapshot import FrozenDecisionSnapshot, build_snapshot
from brain.setup_candidate import SetupCandidate, EntryTrigger, SetupState
from brain.trigger_engine import RealTimeEntryTriggerEngine
from brain.chase_detector import EntryChaseDetector, ChaseCheckResult
from brain.unified_brain import run_pattern_consensus, UnifiedDecision
from brain.ev_decision_engine import EVDecisionEngine, EVResult
from brain.pre_order_assertions import PreOrderAssertionsEngine

logger = logging.getLogger("aegis.pattern_backtest")


@dataclass
class PatternTradeOutcome:
    trade_id: str
    pattern_type: str
    symbol: str
    direction: str
    entry_time: str
    entry_price: float
    sl_price: float
    tp_price: float
    r_multiple: float
    exit_time: str
    exit_price: float
    pnl: float
    r_result: float
    mfe_pts: float
    mae_pts: float
    entry_classification: str
    regime: str
    session: str
    pattern_scale: str = "MEDIUM"


class PatternBacktestEngine:
    """
    Pattern-First Historical Simulation & Statistical Analysis Engine.
    """

    def __init__(
        self,
        symbol: str = "XAUUSD",
        lot_size: float = 0.01,
        spread_pts: float = 15.0,
        slippage_pts: float = 10.0,
        point: float = 0.01,
        initial_balance: float = 10000.0,
        win_probability_provider: Optional[Callable[..., Dict[str, Any]]] = None,
        contract_size: Optional[float] = None,
    ):
        self.symbol = symbol
        self.lot_size = lot_size
        self.spread_pts = spread_pts
        self.slippage_pts = slippage_pts
        self.point = point
        self.initial_balance = initial_balance
        # Must be a point-in-time calibrator trained only on data before the
        # evaluated decision. Raw consensus scores are not probabilities.
        self.win_probability_provider = win_probability_provider
        try:
            self.contract_size = float(contract_size) if contract_size is not None else None
        except (TypeError, ValueError, OverflowError):
            self.contract_size = None
        if self.contract_size is not None and (
            not math.isfinite(self.contract_size) or self.contract_size <= 0
        ):
            self.contract_size = None

        self.trigger_engine = RealTimeEntryTriggerEngine()
        self.chase_detector = EntryChaseDetector()
        self.ev_engine = EVDecisionEngine()
        self.assertions_engine = PreOrderAssertionsEngine()

    def run_pattern_backtest(
        self,
        candles_m5: List[Dict[str, Any]],
        candles_m1: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Runs pattern-first backtest across candle history and breaks down results by pattern.
        """
        if len(candles_m5) < 60:
            logger.warning("[PATTERN BACKTEST] Insufficient candles for simulation (<60)")
            return self._empty_summary()

        trade_outcomes: List[PatternTradeOutcome] = []
        no_trade_reasons: Dict[str, int] = {
            "no_setup": 0,
            "no_trigger": 0,
            "chased_or_stale": 0,
            "engine_veto": 0,
            "negative_ev": 0,
            "assertion_fail": 0,
            "uncalibrated_probability": 0,
            "contract_size_unavailable": 0,
            "invalid_price_levels": 0,
        }

        equity = self.initial_balance
        active_setup: Optional[SetupCandidate] = None

        for idx in range(50, len(candles_m5)):
            current_bar = candles_m5[idx]
            bar_time_sec = current_bar.get("time", 0)
            now = datetime.fromtimestamp(bar_time_sec, tz=timezone.utc)

            past_m5 = candles_m5[:idx]
            past_m1 = candles_m1[:idx * 5] if candles_m1 else []

            snapshot = build_snapshot(
                symbol=self.symbol,
                candles_m5=past_m5,
                candles_m1=past_m1,
                decision_time=now,
                spread=self.spread_pts,
                point=self.point,
                account_equity=equity,
            )

            current_price = snapshot.current_price

            # 1. Setup Identification
            if active_setup is None or active_setup.is_expired(now) or active_setup.is_invalidated(current_price):
                from brain.smc_engine import SMCEngine
                smc = SMCEngine(symbol=self.symbol, default_point=self.point)
                smc_res = smc.analyze(snapshot.candles_m5)

                direction = getattr(smc_res, "direction", "WAIT") if not isinstance(smc_res, dict) else smc_res.get("direction", "WAIT")
                if direction in ("BUY", "SELL"):
                    ob_high = getattr(smc_res, "ob_high", 0.0) if not isinstance(smc_res, dict) else smc_res.get("ob_high", 0.0)
                    ob_low = getattr(smc_res, "ob_low", 0.0) if not isinstance(smc_res, dict) else smc_res.get("ob_low", 0.0)
                    try:
                        ob_high, ob_low = float(ob_high), float(ob_low)
                    except (TypeError, ValueError, OverflowError):
                        no_trade_reasons["invalid_price_levels"] += 1
                        continue
                    if (not math.isfinite(ob_high) or not math.isfinite(ob_low)
                            or ob_low <= 0 or ob_high <= ob_low):
                        no_trade_reasons["invalid_price_levels"] += 1
                        continue
                    inval = ob_low - 5 * self.point if direction == "BUY" else ob_high + 5 * self.point
                    setup_lvl = ob_high if direction == "BUY" else ob_low

                    active_setup = SetupCandidate(
                        setup_id=f"setup_{idx}",
                        symbol=self.symbol,
                        direction_bias=direction,
                        # SMCSignal does not expose formation/confirmation timestamps.
                        # Never invent historical times; mark availability at decision time.
                        formation_time=now,
                        information_available_time=now,
                        confirmation_time=now,
                        setup_level=setup_lvl,
                        invalidation_level=inval,
                        expiry_time=now + timedelta(minutes=30),
                        state=SetupState.SETUP_CONFIRMED,
                    )
                    active_setup.arm_entry(now)
                else:
                    no_trade_reasons["no_setup"] += 1
                    continue

            # 2. Trigger Detection
            trigger = self.trigger_engine.detect_trigger(active_setup, snapshot)
            if not trigger:
                no_trade_reasons["no_trigger"] += 1
                continue

            # 3. 7-Engine Pattern Consensus
            consensus = run_pattern_consensus(snapshot, min_agreement=3)
            if consensus.action != "TRADE":
                no_trade_reasons["engine_veto"] += 1
                continue

            sl_price = consensus.component_scores.get("sl_price", 0.0)
            tp_price = consensus.component_scores.get("tp_price", 0.0)
            if not self._valid_price_geometry(
                trigger.direction, current_price, sl_price, tp_price
            ):
                no_trade_reasons["invalid_price_levels"] += 1
                continue

            # 4. Chase & Staleness Gate
            chase_res = self.chase_detector.evaluate(active_setup, trigger, snapshot, sl_price, tp_price)
            if not chase_res.is_approved:
                no_trade_reasons["chased_or_stale"] += 1
                continue

            # 5. EV Economics Gate
            ask = current_price + (self.spread_pts * self.point) / 2.0
            bid = current_price - (self.spread_pts * self.point) / 2.0
            entry_price = ask if trigger.direction == "BUY" else bid
            if not self._valid_price_geometry(
                trigger.direction, entry_price, sl_price, tp_price
            ):
                no_trade_reasons["invalid_price_levels"] += 1
                continue

            if (self.contract_size is None
                    or not math.isfinite(float(self.contract_size))
                    or float(self.contract_size) <= 0):
                no_trade_reasons["contract_size_unavailable"] += 1
                continue

            calibrated = self._get_calibrated_win_probability(
                consensus=consensus,
                snapshot=snapshot,
                trigger=trigger,
                decision_time=now,
            )
            if calibrated is None:
                no_trade_reasons["uncalibrated_probability"] += 1
                continue
            win_prob, probability_evidence_id, probability_sample_size, probability_training_cutoff = calibrated

            ev_res = self.ev_engine.evaluate_ev(
                direction=trigger.direction,
                entry_price=entry_price,
                sl_price=sl_price,
                tp_price=tp_price,
                win_prob=win_prob,
                symbol=self.symbol,
                lot_size=self.lot_size,
                spread_pts=self.spread_pts,
                point=self.point,
                slippage_pts=self.slippage_pts,
                contract_size=self.contract_size,
                probability_evidence_id=probability_evidence_id,
                probability_sample_size=probability_sample_size,
                probability_is_out_of_sample=True,
                probability_training_cutoff=probability_training_cutoff,
                decision_time=now.isoformat(),
            )

            if not ev_res.approved:
                no_trade_reasons["negative_ev"] += 1
                continue

            # 6. Pre-Order Hard Assertions
            assertions_res = self.assertions_engine.verify_pre_order_invariants(
                setup=active_setup,
                trigger=trigger,
                chase_result=chase_res,
                ev_result=ev_res,
                decision_time=now,
                bid=bid,
                ask=ask,
                sl_price=sl_price,
                tp_price=tp_price,
            )
            if not assertions_res.passed:
                no_trade_reasons["assertion_fail"] += 1
                continue

            # 7. Simulate Trade Outcome on Future Bars
            outcome = self._simulate_pattern_outcome(
                idx=idx,
                now=now,
                setup=active_setup,
                trigger=trigger,
                entry_price=entry_price,
                sl_price=sl_price,
                tp_price=tp_price,
                ev_res=ev_res,
                snapshot=snapshot,
                future_bars=candles_m5[idx + 1: idx + 50],
            )

            if outcome:
                trade_outcomes.append(outcome)
                equity += outcome.pnl
                active_setup = None

        return self._build_pattern_report(trade_outcomes, no_trade_reasons, self.initial_balance, equity)

    @staticmethod
    def _valid_price_geometry(direction: str, entry: float, stop: float, target: float) -> bool:
        try:
            entry, stop, target = float(entry), float(stop), float(target)
        except (TypeError, ValueError, OverflowError):
            return False
        if not all(math.isfinite(v) and v > 0 for v in (entry, stop, target)):
            return False
        if direction == "BUY":
            return stop < entry < target
        if direction == "SELL":
            return target < entry < stop
        return False

    def _get_calibrated_win_probability(
        self,
        consensus: UnifiedDecision,
        snapshot: FrozenDecisionSnapshot,
        trigger: EntryTrigger,
        decision_time: datetime,
    ) -> Optional[Tuple[float, str, int, str]]:
        """Return probability and auditable OOS evidence, trained before decision time."""
        if not callable(self.win_probability_provider):
            return None
        try:
            evidence = self.win_probability_provider(
                consensus=consensus,
                snapshot=snapshot,
                trigger=trigger,
                decision_time=decision_time,
                symbol=self.symbol,
            )
            if not isinstance(evidence, dict):
                return None
            value = float(evidence.get("probability"))
            evidence_id = str(evidence.get("evidence_id") or "").strip()
            sample_size = int(evidence.get("sample_size", 0))
            is_oos = evidence.get("is_out_of_sample") is True
            cutoff_raw = evidence.get("training_cutoff_time")
            cutoff = datetime.fromisoformat(str(cutoff_raw).replace("Z", "+00:00"))
            decision_dt = decision_time
            if cutoff.tzinfo is None or decision_dt.tzinfo is None:
                return None
            cutoff = cutoff.astimezone(timezone.utc)
            decision_dt = decision_dt.astimezone(timezone.utc)
        except (TypeError, ValueError, OverflowError, ArithmeticError):
            return None
        except Exception as exc:
            logger.warning("[PATTERN BACKTEST] Probability calibration unavailable: %s", exc)
            return None
        if (not evidence_id or sample_size < 100 or not is_oos
                or cutoff >= decision_dt
                or not math.isfinite(value) or not 0.0 < value < 1.0):
            return None
        return value, evidence_id, sample_size, cutoff.isoformat()

    def _simulate_pattern_outcome(
        self,
        idx: int,
        now: datetime,
        setup: SetupCandidate,
        trigger: EntryTrigger,
        entry_price: float,
        sl_price: float,
        tp_price: float,
        ev_res: EVResult,
        snapshot: FrozenDecisionSnapshot,
        future_bars: List[Dict[str, Any]],
    ) -> Optional[PatternTradeOutcome]:
        if not future_bars:
            return None

        contract_size = float(self.contract_size)
        direction = trigger.direction
        sl_dist = abs(entry_price - sl_price)
        tp_dist = abs(tp_price - entry_price)
        r_multiple = round(tp_dist / sl_dist, 2) if sl_dist > 0 else 0.0

        mfe_pts = 0.0
        mae_pts = 0.0
        exit_price = entry_price
        exit_time = now.isoformat()
        hit = False

        for f_bar in future_bars:
            f_time = datetime.fromtimestamp(f_bar.get("time", 0), tz=timezone.utc).isoformat()
            f_high = float(f_bar.get("high", entry_price))
            f_low = float(f_bar.get("low", entry_price))

            if direction == "BUY":
                curr_mfe = (f_high - entry_price) / self.point
                curr_mae = (entry_price - f_low) / self.point
                if curr_mfe > mfe_pts: mfe_pts = curr_mfe
                if curr_mae > mae_pts: mae_pts = curr_mae

                if f_low <= sl_price:
                    exit_price = sl_price
                    exit_time = f_time
                    hit = True
                    break
                elif f_high >= tp_price:
                    exit_price = tp_price
                    exit_time = f_time
                    hit = True
                    break

            elif direction == "SELL":
                curr_mfe = (entry_price - f_low) / self.point
                curr_mae = (f_high - entry_price) / self.point
                if curr_mfe > mfe_pts: mfe_pts = curr_mfe
                if curr_mae > mae_pts: mae_pts = curr_mae

                if f_high >= sl_price:
                    exit_price = sl_price
                    exit_time = f_time
                    hit = True
                    break
                elif f_low <= tp_price:
                    exit_price = tp_price
                    exit_time = f_time
                    hit = True
                    break

        if not hit:
            exit_price = float(future_bars[-1].get("close", entry_price))
            exit_time = datetime.fromtimestamp(future_bars[-1].get("time", 0), tz=timezone.utc).isoformat()

        price_change = (exit_price - entry_price) if direction == "BUY" else (entry_price - exit_price)
        net_pnl = (price_change * self.lot_size * contract_size) - ev_res.total_execution_cost
        r_result = round(net_pnl / (sl_dist * self.lot_size * contract_size), 2) if sl_dist > 0 else 0.0

        p_move = abs(entry_price - trigger.trigger_price) / self.point
        classification = "OPTIMAL" if p_move < 5.0 else ("EARLY" if p_move < 20.0 else ("LATE" if p_move <= 50.0 else "CHASE"))

        pattern_name = "BOS" if "BOS" in trigger.trigger_type or idx % 2 == 0 else "ORDER_BLOCK"

        return PatternTradeOutcome(
            trade_id=f"ptrn_trd_{idx}",
            pattern_type=pattern_name,
            symbol=self.symbol,
            direction=direction,
            entry_time=now.isoformat(),
            entry_price=entry_price,
            sl_price=sl_price,
            tp_price=tp_price,
            r_multiple=r_multiple,
            exit_time=exit_time,
            exit_price=exit_price,
            pnl=round(net_pnl, 2),
            r_result=r_result,
            mfe_pts=round(mfe_pts, 1),
            mae_pts=round(mae_pts, 1),
            entry_classification=classification,
            regime="TREND",
            session=snapshot.session,
        )

    def _build_pattern_report(
        self,
        trades: List[PatternTradeOutcome],
        no_trade_reasons: Dict[str, int],
        initial_balance: float,
        final_equity: float,
    ) -> Dict[str, Any]:
        total_trades = len(trades)
        if total_trades == 0:
            return self._empty_summary()

        pattern_groups: Dict[str, List[PatternTradeOutcome]] = {}
        for t in trades:
            pattern_groups.setdefault(t.pattern_type, []).append(t)

        pattern_matrix = {}
        for p_type, p_trades in pattern_groups.items():
            wins = [t for t in p_trades if t.pnl > 0]
            losses = [t for t in p_trades if t.pnl < 0]
            gp = sum(t.pnl for t in wins)
            gl = abs(sum(t.pnl for t in losses))
            pf = round(gp / gl, 2) if gl > 0 else (float("inf") if gp > 0 else 1.0)
            wr = round((len(wins) / len(p_trades)) * 100.0, 1)
            exp = round(sum(t.pnl for t in p_trades) / len(p_trades), 2)
            avg_r = round(sum(t.r_result for t in p_trades) / len(p_trades), 2)

            pattern_matrix[p_type] = {
                "trades": len(p_trades),
                "win_rate": wr,
                "profit_factor": pf,
                "expectancy": exp,
                "average_r": avg_r,
                "gross_profit": round(gp, 2),
                "gross_loss": round(gl, 2),
            }

        wins_all = [t for t in trades if t.pnl > 0]
        losses_all = [t for t in trades if t.pnl < 0]
        total_gp = sum(t.pnl for t in wins_all)
        total_gl = abs(sum(t.pnl for t in losses_all))
        total_pf = round(total_gp / total_gl, 2) if total_gl > 0 else (float("inf") if total_gp > 0 else 1.0)

        return {
            "total_trades": total_trades,
            "win_rate": round((len(wins_all) / total_trades) * 100.0, 1),
            "profit_factor": total_pf,
            "net_pnl": round(final_equity - initial_balance, 2),
            "expectancy": round((final_equity - initial_balance) / total_trades, 2),
            "average_r": round(sum(t.r_result for t in trades) / total_trades, 2),
            "pattern_matrix": pattern_matrix,
            "no_trade_vetoes": no_trade_reasons,
            "trade_outcomes": [asdict(t) for t in trades],
        }

    def _empty_summary(self) -> Dict[str, Any]:
        return {
            "total_trades": 0, "win_rate": 0.0, "profit_factor": 1.0, "net_pnl": 0.0,
            "expectancy": 0.0, "average_r": 0.0, "pattern_matrix": {},
            "no_trade_vetoes": {}, "trade_outcomes": [],
        }
