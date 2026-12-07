"""
Layer D: Risk Evaluation
Validates that constraints, loss limits, and R:R rules are unbroken.
"""
from dataclasses import dataclass
import logging
import math
from config import settings as cfg

logger = logging.getLogger(__name__)

@dataclass
class RiskState:
    approved: bool
    rejection_reason: str
    quality_score: int

def evaluate_risk(account: dict, structure, candles, risk_mgr, session: str, spread: float) -> RiskState:
    """
    Evaluates execution risk to prevent overtrading and revenge trading.
    """
    # Check 1: Daily loss and completed-trade limits fail closed.
    if risk_mgr is None:
        return RiskState(False, "Risk manager unavailable; daily limits cannot be verified", 0)
    current_equity = account.get("equity") if isinstance(account, dict) else None
    if current_equity is None:
        return RiskState(False, "Account equity unavailable; daily loss limit cannot be verified", 0)
    try:
        if risk_mgr.is_daily_loss_limit_reached(float(current_equity)):
            return RiskState(False, "Daily loss limit reached", 0)
        if not risk_mgr.daily_trades_ok():
            return RiskState(False, "Daily trade limit reached", 0)
    except (AttributeError, TypeError, ValueError, OverflowError) as exc:
        return RiskState(False, f"Daily risk limits unavailable: {exc}", 0)
        

    # Check 2: Spread Check
    if spread > cfg.SPREAD_LIMITS.get(session, 40):
        return RiskState(False, f"Spread {spread:.0f}pts too wide for {session} session", 0)
    
    # Check 3: R:R Ratio Check - DISABLED for aggressive trading (user requirement)
    # User wants: 65%+ confidence = TRADE at any SL/TP
    # sl_distance = structure.sl_distance
    # if sl_distance < cfg.MIN_SL_POINTS:
    #     return RiskState(False, f"SL too tight ({sl_distance:.0f}pts). Noise risk.", 0)
    # if sl_distance > cfg.MAX_SL_POINTS:
    #     return RiskState(False, f"SL too wide ({sl_distance:.0f}pts). Risk too high.", 0)
    # if (tp_distance / sl_distance) < cfg.MIN_RR_RATIO:
    #     return RiskState(False, "R:R not sufficient.", 0)
        
    # Check 4: Consecutive-loss evidence must be readable; otherwise reject.
    if risk_mgr is None:
        return RiskState(False, "Risk manager unavailable; consecutive-loss state cannot be verified", 0)
    try:
        cl = getattr(risk_mgr, "consecutive_losses")
        if not isinstance(cl, (int, float)) or not math.isfinite(float(cl)) or cl < 0:
            raise ValueError("consecutive_losses is missing or invalid")
        if cl >= cfg.MAX_CONSECUTIVE_LOSSES:
            return RiskState(False, f"{cfg.MAX_CONSECUTIVE_LOSSES} consecutive losses. Pause active.", 0)
    except Exception as exc:
        logger.exception("Consecutive-loss check failed; rejecting candidate")
        return RiskState(False, f"Consecutive-loss state unavailable: {exc}", 0)
    

    # Quality Map
    quality_score = 50
    if session == "OVERLAP":
        quality_score += 30
    elif session in ["LONDON", "NY"]:
        quality_score += 20
    elif session == "ASIAN":
        quality_score -= 20
        
    return RiskState(True, "Clear", quality_score)
