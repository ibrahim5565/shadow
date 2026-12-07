"""
===========================================================================
AEGIS GOLD — Isotonic Confidence Calibration Trainer (Quant Features - Step 3)
===========================================================================

PURPOSE:
--------
Fits an Isotonic Regression model mapping OMEGA's raw confidence scores (50–100%)
to empirical win probabilities.
Replaces binary/heuristics with calibrated probabilities.
Calculates Expected Calibration Error (ECE) and Brier Score before & after calibration.
Saves model artifact to data/calibration_model.json.

USAGE:
    .venv_cuda\\Scripts\\python.exe -m brain.train_calibration
===========================================================================
"""

import csv
import json
import logging
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from sklearn.isotonic import IsotonicRegression

BASE_DIR = Path(__file__).parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("aegis.train_calibration")

ATTRIBUTION_DB = BASE_DIR / "data" / "attribution.db"
JOURNAL_CSV    = BASE_DIR / "data" / "journal.csv"
MODEL_OUT_PATH = BASE_DIR / "data" / "calibration_model.json"
MIN_CALIBRATION_TRADES = 200


def load_trade_calibration_data() -> tuple:
    """Load only real completed trade outcomes; never synthesize calibration data."""
    confidences = []
    outcomes = []

    if ATTRIBUTION_DB.exists():
        try:
            with sqlite3.connect(str(ATTRIBUTION_DB)) as conn:
                rows = conn.execute(
                    "SELECT confidence, outcome FROM attributions "
                    "WHERE timestamp IS NOT NULL AND timestamp != '' "
                    "ORDER BY timestamp ASC, id ASC"
                ).fetchall()
            for conf, outcome in rows:
                if conf is None or outcome not in ("WIN", "LOSS"):
                    continue
                value = float(conf)
                if np.isfinite(value) and 0.0 <= value <= 100.0:
                    confidences.append(value)
                    outcomes.append(1 if outcome == "WIN" else 0)
            if len(confidences) >= MIN_CALIBRATION_TRADES:
                logger.info("Loaded %d real outcomes from attribution.db", len(confidences))
                return np.asarray(confidences), np.asarray(outcomes)
        except Exception as exc:
            logger.warning("Could not read attribution.db: %s", exc)

    # Current journal schema uses signal_score; confidence is accepted for legacy files.
    confidences.clear()
    outcomes.clear()
    if JOURNAL_CSV.exists():
        try:
            journal_records = []
            with open(JOURNAL_CSV, newline="", encoding="utf-8-sig") as handle:
                reader = csv.DictReader(handle)
                for row in reader:
                    try:
                        timestamp_text = row.get("timestamp")
                        if not timestamp_text:
                            continue
                        timestamp = datetime.fromisoformat(
                            timestamp_text.replace("Z", "+00:00")
                        )
                        if timestamp.tzinfo is None:
                            logger.warning("Skipping journal row with timezone-naive timestamp.")
                            continue
                        timestamp = timestamp.astimezone(timezone.utc)
                        confidence = float(row.get("signal_score") or row.get("confidence") or 0)
                        pnl_text = row.get("pnl_usd")
                        if pnl_text in (None, ""):
                            continue
                        pnl = float(pnl_text)
                        if confidence < 30 or not np.isfinite(confidence) or not np.isfinite(pnl) or pnl == 0:
                            continue
                        journal_records.append((timestamp, confidence, 1 if pnl > 0 else 0))
                    except (ValueError, TypeError, OverflowError):
                        continue
            journal_records.sort(key=lambda item: item[0])
            confidences.extend(item[1] for item in journal_records)
            outcomes.extend(item[2] for item in journal_records)
        except Exception as exc:
            logger.warning("Could not read journal.csv: %s", exc)

    if len(confidences) < MIN_CALIBRATION_TRADES:
        logger.warning(
            "Calibration skipped: %d/%d real completed trades available; no synthetic data generated.",
            len(confidences), MIN_CALIBRATION_TRADES,
        )
        return np.asarray([], dtype=float), np.asarray([], dtype=int)

    logger.info("Loaded %d real completed outcomes from journal.csv", len(confidences))
    return np.asarray(confidences), np.asarray(outcomes)


def compute_brier_score(y_true: np.ndarray, y_prob: np.ndarray) -> float:
    """Mean Squared Error between true outcomes (0/1) and predicted probabilities (0..1)."""
    return float(np.mean((y_true - y_prob) ** 2))


def compute_ece(y_true: np.ndarray, y_prob: np.ndarray, n_bins: int = 5) -> float:
    """Expected Calibration Error (ECE) across decile bins."""
    bins = np.linspace(0.5, 1.0, n_bins + 1)
    ece = 0.0
    total = len(y_true)

    for i in range(n_bins):
        bin_lower, bin_upper = bins[i], bins[i + 1]
        idx = np.where((y_prob >= bin_lower) & (y_prob < bin_upper))[0]
        if len(idx) == 0:
            continue
        acc = np.mean(y_true[idx])
        conf = np.mean(y_prob[idx])
        ece += (len(idx) / total) * abs(acc - conf)

    return float(ece)


def main():
    logger.info("=" * 60)
    logger.info("AEGIS ISOTONIC CONFIDENCE CALIBRATION TRAINER")
    logger.info("=" * 60)

    confidences, outcomes = load_trade_calibration_data()
    if len(confidences) < MIN_CALIBRATION_TRADES:
        logger.warning(
            "No calibration artifact written: %d/%d real completed trades.",
            len(confidences), MIN_CALIBRATION_TRADES,
        )
        return False
    logger.info("Processing %d real completed samples for calibration fitting...", len(confidences))

    # Chronological 80/20 split: fit isotonic mapping on earlier real trades
    # and evaluate exactly once on the untouched latest segment.
    x_all = confidences / 100.0
    y_all = outcomes
    split = int(len(x_all) * 0.80)
    x_train, y_train = x_all[:split], y_all[:split]
    x_test, y_test = x_all[split:], y_all[split:]
    if len(x_test) < 30 or len(np.unique(y_train)) != 2 or len(np.unique(y_test)) != 2:
        logger.warning(
            "Calibration skipped: chronological train/test partitions need both classes "
            "and at least 30 untouched test trades (train=%d test=%d).",
            len(x_train), len(x_test),
        )
        return False

    iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")
    iso.fit(x_train, y_train)
    calibrated_probs = iso.predict(x_test)
    confidences = confidences[split:]
    outcomes = y_test
    x_raw = x_test
    y_true = y_test

    # Reliability Diagram Data per Decile Bucket
    bins = [(50, 60), (60, 70), (70, 80), (80, 90), (90, 100)]
    decile_table = []

    print()
    print("=" * 65)
    print("  RELIABILITY DIAGRAM DECILE TABLE")
    print("=" * 65)
    print("  Bucket    Count  Stated Mid  Realized WR  Calibrated WR  Bias")
    print("  " + "-" * 61)

    for lo, hi in bins:
        idx = np.where((confidences >= lo) & (confidences < hi))[0]
        if len(idx) == 0:
            continue
        stated_mid = (lo + hi) / 2.0
        realized_wr = float(np.mean(outcomes[idx])) * 100.0
        calib_wr = float(np.mean(calibrated_probs[idx])) * 100.0
        bias = realized_wr - stated_mid

        decile_table.append({
            "bucket": f"{lo}-{hi}%",
            "count": len(idx),
            "stated_midpoint": stated_mid,
            "realized_win_rate": round(realized_wr, 2),
            "calibrated_win_rate": round(calib_wr, 2),
            "bias": round(bias, 2),
        })

        print(f"  {lo:2d}-{hi:2d}%    {len(idx):5d}   {stated_mid:6.1f}%     {realized_wr:7.1f}%      {calib_wr:7.1f}%    {bias:+5.1f}%")
    print("=" * 65)
    print()

    # Metrics
    raw_brier = compute_brier_score(y_true, x_raw)
    cal_brier = compute_brier_score(y_true, calibrated_probs)
    raw_ece   = compute_ece(y_true, x_raw)
    cal_ece   = compute_ece(y_true, calibrated_probs)

    print("=" * 60)
    print("  CALIBRATION METRICS COMPARISON")
    print("=" * 60)
    print(f"  Uncalibrated Brier Score : {raw_brier:.4f}")
    print(f"  Calibrated Brier Score   : {cal_brier:.4f}  (Improvement: {raw_brier - cal_brier:+.4f})")
    print(f"  Uncalibrated ECE         : {raw_ece:.4f}")
    print(f"  Calibrated ECE           : {cal_ece:.4f}  (Improvement: {raw_ece - cal_ece:+.4f})")
    print("=" * 60)
    print()

    # Build evaluation grid for runtime lookup (50% to 100% in 1% steps)
    grid_conf = np.linspace(0.50, 1.00, 51)
    grid_calibrated = iso.predict(grid_conf)
    lookup_table = {int(c * 100): round(float(p) * 100, 2) for c, p in zip(grid_conf, grid_calibrated)}

    # Save artifact
    artifact = {
        "model_type": "Isotonic Regression",
        "fitted_at": datetime.now(timezone.utc).isoformat(),
        "total_trades_fitted": split,
        "untouched_test_trades": len(y_test),
        "uncalibrated_brier": round(raw_brier, 4),
        "calibrated_brier": round(cal_brier, 4),
        "uncalibrated_ece": round(raw_ece, 4),
        "calibrated_ece": round(cal_ece, 4),
        "decile_table": decile_table,
        "confidence_lookup_table": lookup_table,
    }

    MODEL_OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(MODEL_OUT_PATH, "w") as f:
        json.dump(artifact, f, indent=2)

    logger.info("Isotonic Calibration artifact saved to %s", MODEL_OUT_PATH)


if __name__ == "__main__":
    main()
