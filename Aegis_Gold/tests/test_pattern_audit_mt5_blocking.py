"""Verify pattern-audit imports with MT5 blocked in an isolated child process."""
import os
import subprocess
import sys
import textwrap
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_mt5_blocking_is_isolated_from_the_pytest_process():
    script = textwrap.dedent(
        r"""
        import sys
        sys.modules["MetaTrader5"] = None

        try:
            import MetaTrader5
        except (ImportError, TypeError):
            pass
        else:
            raise AssertionError("MetaTrader5 import should have been blocked")

        import numpy as np
        import pandas as pd
        from scripts.pattern_audit.pattern_detector import (
            detect_patterns_closed_candles_only,
            reset_pattern_state,
        )
        from scripts.pattern_audit.live_state_simulator import (
            SimulatedClock,
            simulate_state_at_bar,
        )
        from scripts.pattern_audit.funnel_logger import FunnelLogger

        np.random.seed(42)
        base_time = 1700000000.0
        data = []
        price = 2500.0
        for i in range(50):
            price += np.random.uniform(-1, 1)
            data.append({
                "time": base_time + i * 300,
                "open": price - 0.5,
                "high": price + 1.0,
                "low": price - 1.5,
                "close": price,
                "spread": 20,
            })

        frame = pd.DataFrame(data)
        reset_pattern_state()
        patterns = detect_patterns_closed_candles_only(
            candles=frame, symbol="XAUUSD", point=0.01, timeframe="M5"
        )
        FunnelLogger()

        # Exercise simulated-clock integration whenever the synthetic series
        # yields a qualifying pattern; offline imports are tested regardless.
        if patterns:
            state = simulate_state_at_bar(
                bar_timestamp=patterns[0].timestamp,
                symbol="XAUUSD",
                candles=frame,
                bar_index=int(patterns[0].candle_index),
                estimated_spread=25.0,
                daily_trades_so_far=0,
                consecutive_losses_so_far=0,
                broker_offset_hours=None,
            )
            with SimulatedClock(state.candle_time_utc):
                pass

        print(f"offline audit import OK; patterns={len(patterns)}")
        """
    )
    env = os.environ.copy()
    current_path = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(PROJECT_ROOT) + (
        os.pathsep + current_path if current_path else ""
    )

    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, (
        "MT5-blocked subprocess failed.\n"
        f"stdout:\n{completed.stdout}\n"
        f"stderr:\n{completed.stderr}"
    )
    assert "offline audit import OK" in completed.stdout
