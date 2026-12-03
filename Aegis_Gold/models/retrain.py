"""
Aegis-Gold v4.0 — Phase 3 ML Retraining (Profit-Factor Optimised)
Weekly auto-retrain of XGBoost model from journal data.

PROFIT FACTOR OPTIMIZATION:
- Training samples are weighted by profit magnitude (larger wins/losses = higher weight)
- This makes the model optimize for PF rather than raw accuracy
- High-quality setups that contribute most to gross profit get learned preferentially

ONLY activate after 200+ trades with profitable base strategy.
"""

import os
import csv
import math
import logging
from datetime import datetime, timezone

logger = logging.getLogger("aegis.retrain")

JOURNAL_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "journal.csv")
MODEL_PATH = os.path.join(os.path.dirname(__file__), "xgboost_model.candidate.json")
MIN_TRADES = 300


def load_journal_data():
    """Load real, timestamped trade rows in chronological order.

    Returns feature rows, binary net-P&L labels, and raw net-P&L values.
    Rows without a valid realized pnl_usd or timestamp are excluded.
    """
    if not os.path.exists(JOURNAL_PATH):
        logger.warning("No journal file found at %s", JOURNAL_PATH)
        return None, None, None

    records = []
    with open(JOURNAL_PATH, "r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            try:
                # The journal's pnl_usd is the realized account-currency outcome.
                # Never substitute missing values or use raw price points as P&L.
                pnl_text = row.get("pnl_usd")
                if pnl_text in (None, ""):
                    continue
                pnl = float(pnl_text)
                if not math.isfinite(pnl) or pnl == 0:
                    continue

                timestamp = row.get("timestamp", "")
                if not timestamp:
                    continue
                dt = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))

                # Only use fields actually present in the main journal schema
                # and known at entry. Do not fabricate absent velocity/momentum.
                signal_score = float(row.get("signal_score") or 0.0)
                spread = float(row.get("spread_at_entry") or 0.0)
                direction = {"BUY": 1.0, "SELL": -1.0}.get(
                    str(row.get("direction", "")).upper(), 0.0
                )
                session = row.get("session", "UNKNOWN")
                session_val = {
                    "LONDON": 1.0, "NY": 0.8, "OVERLAP": 0.9, "ASIAN": 0.5,
                }.get(session, 0.5)
                hour = dt.hour + dt.minute / 60.0
                time_sin = math.sin(2 * math.pi * hour / 24)
                time_cos = math.cos(2 * math.pi * hour / 24)

                features = [signal_score / 100.0, direction, spread, session_val, time_sin, time_cos]
                if not all(math.isfinite(value) for value in features):
                    continue
                records.append((dt, features, 1 if pnl > 0 else 0, pnl))
            except (ValueError, TypeError, OverflowError):
                logger.debug("Skipping malformed journal row during retraining.")
                continue

    records.sort(key=lambda item: item[0])
    if not records:
        logger.warning("No valid timestamped rows with realized net pnl_usd found.")
        return None, None, None

    features = [item[1] for item in records]
    labels = [item[2] for item in records]
    net_pnls = [item[3] for item in records]
    gross_profit = sum(value for value in net_pnls if value > 0)
    gross_loss = abs(sum(value for value in net_pnls if value < 0))
    dataset_pf = gross_profit / gross_loss if gross_loss > 0 else float("inf")

    logger.info(
        "Loaded %d chronological real trades | net-P&L PF diagnostic=%.3f",
        len(features), dataset_pf,
    )
    return features, labels, net_pnls


def retrain():
    """Train/validate/test chronologically; never use final test for early stopping."""
    features, labels, net_pnls = load_journal_data()
    n = len(features) if features is not None else 0
    if n < MIN_TRADES:
        logger.warning("Retraining skipped: %d/%d valid trades required.", n, MIN_TRADES)
        return False

    try:
        import numpy as np
        import xgboost as xgb

        X = np.asarray(features, dtype=float)
        y = np.asarray(labels, dtype=int)
        pnl = np.asarray(net_pnls, dtype=float)
        if len(np.unique(y)) != 2:
            logger.warning("Retraining skipped: labels must contain both wins and losses.")
            return False

        # Strict chronological 70/15/15 split: train, early-stopping validation,
        # and untouched final test. No shuffling at any stage.
        train_end = int(n * 0.70)
        validation_end = int(n * 0.85)
        X_train, y_train, pnl_train = X[:train_end], y[:train_end], pnl[:train_end]
        X_val, y_val = X[train_end:validation_end], y[train_end:validation_end]
        X_test, y_test = X[validation_end:], y[validation_end:]
        if min(len(X_train), len(X_val), len(X_test)) == 0:
            logger.warning("Retraining skipped: chronological partitions are empty.")
            return False
        if any(len(np.unique(part)) != 2 for part in (y_train, y_val, y_test)):
            logger.warning("Retraining skipped: each chronological partition must contain both classes.")
            return False

        # Compute magnitude weights from training P&L only. Validation/test
        # outcomes must not influence preprocessing or training weights.
        scale = float(np.max(np.abs(pnl_train)))
        if not math.isfinite(scale) or scale <= 0:
            logger.warning("Retraining skipped: invalid training P&L scale.")
            return False
        train_weights = 0.1 + np.abs(pnl_train) / scale

        dtrain = xgb.DMatrix(X_train, label=y_train, weight=train_weights)
        dval = xgb.DMatrix(X_val, label=y_val)
        dtest = xgb.DMatrix(X_test, label=y_test)

        params = {
            "objective": "binary:logistic",
            "eval_metric": "auc",
            "max_depth": 3,
            "eta": 0.05,
            "subsample": 0.8,
            "colsample_bytree": 0.8,
            "min_child_weight": 5,
            "lambda": 2.0,
            "alpha": 0.5,
            "seed": 42,
        }

        logger.info(
            "[XGB] Chronological split: train=%d validation=%d untouched_test=%d",
            len(X_train), len(X_val), len(X_test),
        )
        selection_model = xgb.train(
            params,
            dtrain,
            num_boost_round=500,
            evals=[(dval, "validation")],
            early_stopping_rounds=20,
            verbose_eval=False,
        )

        best_iteration = int(getattr(selection_model, "best_iteration", 0))
        selected_rounds = max(1, best_iteration + 1)

        # Refit on train+validation with the round count selected using validation.
        # The final test remains completely unseen until the single final evaluation.
        X_development = X[:validation_end]
        y_development = y[:validation_end]
        pnl_development = pnl[:validation_end]
        development_scale = float(np.max(np.abs(pnl_development)))
        development_weights = 0.1 + np.abs(pnl_development) / development_scale
        ddevelopment = xgb.DMatrix(
            X_development, label=y_development, weight=development_weights
        )
        final_model = xgb.train(
            params,
            ddevelopment,
            num_boost_round=selected_rounds,
            verbose_eval=False,
        )

        predictions = final_model.predict(dtest)
        accuracy = float(np.mean((predictions >= 0.5) == y_test))
        logger.info(
            "[XGB FINAL TEST] n=%d accuracy=%.4f selected_rounds=%d. "
            "Test data was not used for early stopping or model selection.",
            len(y_test), accuracy, selected_rounds,
        )

        final_model.save_model(MODEL_PATH)
        logger.info("Chronologically validated model saved to %s", MODEL_PATH)
        return True

    except ImportError:
        logger.error("XGBoost not installed. Run: pip install xgboost")
        return False
    except Exception as exc:
        logger.exception("Retraining failed: %s", exc)
        return False


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print("═══ Aegis-Gold v4.0 — ML Retrain ═══")
    success = retrain()
    if success:
        print("✅ Model retrained successfully")
    else:
        print("❌ Retraining skipped or failed")
