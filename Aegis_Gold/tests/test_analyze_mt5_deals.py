import importlib.util
from datetime import datetime, timezone
from pathlib import Path
import unittest


SCRIPT = Path(__file__).parents[1] / "analyze_mt5_deals.py"
SPEC = importlib.util.spec_from_file_location("analyze_mt5_deals", SCRIPT)
ANALYZER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ANALYZER)


class AnalyzeMT5DealsTests(unittest.TestCase):
    def test_position_net_pnl_and_performance_metrics(self):
        deals = [
            {"position_id": 11, "time": datetime.fromtimestamp(1000, timezone.utc),
             "symbol": "XAUUSD", "type": 0, "entry": 0, "volume": 0.01,
             "profit": 0, "commission": -0.2, "swap": 0, "fee": 0},
            {"position_id": 11, "time": datetime.fromtimestamp(1300, timezone.utc),
             "symbol": "XAUUSD", "type": 1, "entry": 1, "volume": 0.01,
             "profit": 10, "commission": -0.5, "swap": -1, "fee": -0.1,
             "reason": "SL"},
            {"position_id": 22, "time": datetime.fromtimestamp(1400, timezone.utc),
             "symbol": "XAUUSD", "type": 1, "entry": 0, "volume": 0.02,
             "profit": 0, "commission": -0.2, "swap": 0, "fee": 0},
            {"position_id": 22, "time": datetime.fromtimestamp(1600, timezone.utc),
             "symbol": "XAUUSD", "type": 0, "entry": 1, "volume": 0.02,
             "profit": -5, "commission": -0.8, "swap": 0, "fee": 0,
             "reason": "SL"},
        ]
        positions = ANALYZER.aggregate_positions(deals)
        self.assertEqual(len(positions), 2)
        self.assertAlmostEqual(positions[0]["net_pnl"], 8.2)
        self.assertAlmostEqual(positions[1]["net_pnl"], -6.0)

        report = ANALYZER.analyse(positions, initial_equity=1000)
        self.assertEqual(report["closed_positions"], 2)
        self.assertEqual(report["per_position"][0]["position_id"], 11)
        self.assertAlmostEqual(report["per_position"][0]["net_pnl"], 8.2)
        self.assertEqual(report["per_position"][1]["close_reason"], "SL")
        self.assertEqual(report["win_rate_pct"], 50.0)
        self.assertAlmostEqual(report["profit_factor"], 8.2 / 6.0, places=3)
        self.assertAlmostEqual(report["expectancy_per_position"], 1.1)
        self.assertAlmostEqual(report["average_win"], 8.2)
        self.assertAlmostEqual(report["average_loss"], -6.0)
        self.assertAlmostEqual(report["max_drawdown_currency"], 6.0)
        self.assertEqual(report["losses_closed_under_5_minutes"], 1)
        self.assertEqual(report["by_symbol"]["XAUUSD"]["positions"], 2)
        self.assertEqual(report["by_direction"]["BUY"]["positions"], 1)
        self.assertEqual(report["by_direction"]["SELL"]["positions"], 1)
        self.assertEqual(report["by_close_reason"]["SL"]["positions"], 2)

    def test_analyzer_does_not_import_aegis_trading_modules(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("from brain", source)
        self.assertNotIn("from modules", source)
        self.assertNotIn("order_send", source)


if __name__ == "__main__":
    unittest.main()
