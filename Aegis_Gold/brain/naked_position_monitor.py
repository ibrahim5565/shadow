"""
Naked Position Monitor & Emergency SL Attacher
==============================================
Periodically checks for any live/demo open position where sl == 0.0.
If found:
  1. Logs a CRITICAL alert.
  2. Sends an immediate Telegram alert.
  3. Attempts to attach an emergency hard SL (150pts for XAUUSD, 40pts for EURUSD) via TRADE_ACTION_SLTP.
  4. If attaching emergency SL fails, market-closes the position to eliminate naked broker risk.
"""

import logging
import MetaTrader5 as mt5
from typing import List, Dict, Any

logger = logging.getLogger("aegis.naked_position_monitor")


def check_and_protect_open_positions(gateway=None, telegram=None) -> List[Dict[str, Any]]:
    """
    Scans MT5 open positions for sl == 0.0.
    Returns list of naked positions processed.
    """
    naked_found = []
    try:
        if gateway is None:
            logger.critical(
                "[NAKED POSITION] MT5Gateway is required to scope ownership and enforce execution policy; "
                "no account-wide scan or order action will be attempted."
            )
            return []

        # Gateway filters positions by Aegis MAGIC_NUMBER. Never manage manual
        # trades or positions belonging to another EA.
        positions = gateway.get_open_positions()
        if not positions:
            return []

        for pos in positions:
            if pos.sl == 0.0 or pos.sl is None:
                symbol = pos.symbol
                ticket = pos.ticket
                direction = "BUY" if pos.type == mt5.ORDER_TYPE_BUY else "SELL"
                entry_price = pos.price_open
                volume = pos.volume

                is_gold = "XAU" in symbol.upper() or "GOLD" in symbol.upper()
                default_floor_pts = 150 if is_gold else 40
                point = 0.01 if is_gold else 0.00001
                digits = 2 if is_gold else 5

                info = mt5.symbol_info(symbol)
                if info:
                    point = info.point
                    digits = info.digits

                # Calculate emergency SL price
                if direction == "BUY":
                    emergency_sl = round(entry_price - (default_floor_pts * point), digits)
                else:
                    emergency_sl = round(entry_price + (default_floor_pts * point), digits)

                msg = (
                    f"[ALERT] [EMERGENCY NAKED POSITION DETECTED] Ticket #{ticket} ({symbol} {direction} {volume} lot @ {entry_price}) "
                    f"has NO SL ON BROKER (sl=0.0)! Attaching emergency SL at {emergency_sl} ({default_floor_pts}pts)..."
                )
                logger.critical(msg)
                if telegram:
                    try:
                        telegram.send(f"[ALERT] <b>[EMERGENCY NAKED POSITION]</b> Ticket #{ticket} ({symbol} {direction}) sl=0.0! Attaching hard SL @ {emergency_sl}...")
                    except Exception:
                        pass

                # All order modifications/closures must pass through MT5Gateway.
                # The gateway enforces EXECUTION_ENABLED, DEMO account verification,
                # broker order_check, and the same execution policy as new entries.
                if gateway is None:
                    logger.critical(
                        "[NAKED POSITION] No MT5Gateway supplied; no automated order action "
                        "was attempted for ticket #%s. Manual broker-terminal review required.",
                        ticket,
                    )
                    if telegram:
                        telegram.send(
                            f"⛔ Naked position #{ticket} has no SL. Automated protection is "
                            "unavailable; inspect and manage it manually in MT5."
                        )
                else:
                    attached = gateway.modify_sl(ticket, symbol, emergency_sl)
                    if attached:
                        logger.info(
                            "[OK] [EMERGENCY SL REQUEST ACCEPTED] Ticket #%s SL=%s",
                            ticket, emergency_sl,
                        )
                        if telegram:
                            try:
                                telegram.send(
                                    f"✅ <b>[EMERGENCY SL REQUEST ACCEPTED]</b> "
                                    f"Ticket #{ticket} SL={emergency_sl}. Verify in MT5."
                                )
                            except Exception:
                                pass
                    else:
                        # Do not bypass the gateway when the SL request fails.
                        # If execution is disabled or account verification fails,
                        # leave the position untouched and request manual action.
                        permitted = gateway._execution_permitted(
                            "emergency close naked position"
                        )
                        if not permitted:
                            logger.critical(
                                "[NAKED POSITION] Automated protection/close blocked by "
                                "execution safety policy for ticket #%s. Manual MT5 action required.",
                                ticket,
                            )
                            if telegram:
                                try:
                                    telegram.send(
                                        f"⛔ Naked position #{ticket} still has no SL. "
                                        "Automated action is blocked by the execution safety lock. "
                                        "Manage it manually in MT5."
                                    )
                                except Exception:
                                    pass
                        else:
                            logger.error(
                                "[NAKED POSITION] SL request was not accepted for ticket #%s; "
                                "attempting gateway-guarded close.",
                                ticket,
                            )
                            close_result = gateway.close_position(pos)
                            if close_result is not None:
                                logger.warning(
                                    "[NAKED POSITION] Broker accepted close request for ticket #%s; "
                                    "verify the remaining position in MT5.",
                                    ticket,
                                )
                            else:
                                logger.critical(
                                    "[NAKED POSITION] Gateway did not accept close request for ticket #%s. "
                                    "Manual MT5 action required.",
                                    ticket,
                                )

                naked_found.append({
                    "ticket": ticket,
                    "symbol": symbol,
                    "direction": direction,
                    "entry_price": entry_price,
                    "emergency_sl": emergency_sl
                })

    except Exception as exc:
        logger.error(f"Error checking naked positions: {exc}")

    return naked_found
