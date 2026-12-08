"""MT5 deal-to-position identity resolution."""
from __future__ import annotations


def position_id_from_deal(deal_ticket: int, deals) -> int | None:
    """Return position_id only from the exact MT5 deal ticket; never infer from order ID."""
    try:
        expected_ticket = int(deal_ticket)
    except (TypeError, ValueError):
        return None
    if expected_ticket <= 0 or not deals:
        return None
    for deal in deals:
        try:
            ticket = int(getattr(deal, "ticket", 0))
            position_id = int(getattr(deal, "position_id", 0))
        except (TypeError, ValueError):
            continue
        if ticket == expected_ticket and position_id > 0:
            return position_id
    return None


def journal_row_matches_position_id(row: dict, position_id: int) -> bool:
    """Match a close event only to the explicit position_id journal column."""
    if not isinstance(row, dict) or position_id is None:
        return False
    return str(row.get("position_id") or "") == str(position_id)
