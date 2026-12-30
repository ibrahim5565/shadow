"""Explicitly test-scoped synthetic evidence for downstream authorization tests.

This helper is never imported by the runtime application. It allows downstream
risk, cost, causality, and order-shape tests to exercise their intended code
without fabricating or weakening production edge evidence.
"""
import time
from unittest.mock import patch

import brain.brain as brain_module


def synthetic_edge_evidence_patch():
    original_attach = brain_module._attach_authorization

    def _attach_with_test_only_evidence(decision, *args, **kwargs):
        if getattr(decision, "action", None) == "TRADE":
            decision.edge_evidence_id = "TEST_ONLY_SYNTHETIC_OOS_EDGE"
            decision.cost_model_id = "TEST_ONLY_SYNTHETIC_BROKER_COST_MODEL"
            decision.expected_value_usd = 5.0
            decision.spread_cost_usd = 0.10
            decision.risk_usd = 1.0
            # Treat the synthetic test signal as a newly closed M5 candle:
            # its close timestamp (bar-open + 300s) is approximately now.
            decision.signal_timestamp = time.time() - 300.0
        return original_attach(decision, *args, **kwargs)

    return patch.object(
        brain_module,
        "_attach_authorization",
        side_effect=_attach_with_test_only_evidence,
    )
