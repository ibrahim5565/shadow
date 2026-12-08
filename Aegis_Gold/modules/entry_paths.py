"""Explicit preflight entry points for the ranked and queued signal routes."""
from __future__ import annotations


def ranked_entry_allowed(gateway, *, symbol, direction, lot, tp_points, sl_points, safety_context):
    result = gateway.validate_entry(
        symbol, direction, lot, tp_points, sl_points, safety_context
    )
    return bool(result and result.allowed), getattr(result, "reason", "NO_GATE_RESULT")


def queued_entry_allowed(gateway, *, symbol, direction, lot, tp_points, sl_points, safety_context):
    result = gateway.validate_entry(
        symbol, direction, lot, tp_points, sl_points, safety_context
    )
    return bool(result and result.allowed), getattr(result, "reason", "NO_GATE_RESULT")
