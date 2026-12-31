"""Regression coverage for the queued-candidate direction risk gate."""

import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MAIN_SOURCE = ROOT / "core" / "main.py"


def test_queued_candidate_passes_decision_direction_to_risk_gate():
    tree = ast.parse(MAIN_SOURCE.read_text(encoding="utf-8"))

    queue_guards = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.BoolOp)
        and any(
            isinstance(child, ast.Attribute)
            and child.attr == "signal_queue"
            for child in ast.walk(node.test)
        )
    ]
    assert queue_guards, "queued-candidate processing guard was not found"

    calls = [
        call
        for guard in queue_guards
        for call in ast.walk(guard)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr == "can_trade"
        and isinstance(call.func.value, ast.Name)
        and call.func.value.id == "risk"
    ]
    assert calls, "queued-candidate risk.can_trade call was not found"

    assert any(
        any(
            keyword.arg == "direction"
            and isinstance(keyword.value, ast.Attribute)
            and keyword.value.attr == "direction"
            and isinstance(keyword.value.value, ast.Name)
            and keyword.value.value.id == "decision"
            for keyword in call.keywords
        )
        for call in calls
    ), "queued candidate must pass decision.direction to risk.can_trade"
