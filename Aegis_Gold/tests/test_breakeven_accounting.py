from modules.risk_manager import RiskManager


def test_breakeven_does_not_count_as_win_or_loss_or_reset_streak():
    risk = RiskManager(gateway=None)
    risk.consecutive_losses = 2
    risk.today_wins = 3
    risk.today_losses = 4

    risk.on_trade_close(0.0)

    assert risk.consecutive_losses == 2
    assert risk.today_wins == 3
    assert risk.today_losses == 4
    assert list(risk.recent_pnls) == [0.0]


def test_positive_close_counts_as_win_and_resets_loss_streak():
    risk = RiskManager(gateway=None)
    risk.consecutive_losses = 2

    risk.on_trade_close(1.0)

    assert risk.consecutive_losses == 0
    assert risk.today_wins == 1
    assert risk.today_losses == 0


def test_negative_close_counts_as_loss(tmp_path):
    risk = RiskManager(gateway=None)
    risk.symbol_stopout_cooldowns_path = str(tmp_path / "symbol_stopout_cooldowns.json")

    risk.on_trade_close(-1.0, symbol="XAUUSD")

    assert risk.consecutive_losses == 1
    assert risk.today_wins == 0
    assert risk.today_losses == 1


def test_risk_outcome_uses_net_usd_pnl_and_not_price_points(tmp_path):
    risk = RiskManager(gateway=None)
    risk.symbol_stopout_cooldowns_path = str(tmp_path / "symbol_stopout_cooldowns.json")

    # A positive price move can still be a net loss after trading costs.
    risk.on_trade_close(-0.25, symbol="EURUSD")
    assert risk.consecutive_losses == 1
    assert risk.today_losses == 1
    assert risk.today_wins == 0

    # A negative price move can still be a net win after the full deal history.
    risk.on_trade_close(0.40)
    assert risk.consecutive_losses == 0
    assert risk.today_losses == 1
    assert risk.today_wins == 1


def test_cvar_history_is_recorded_in_net_usd():
    risk = RiskManager(gateway=None)
    risk.recent_pnls.extend([-10.0, -8.0, -6.0, -4.0, -2.0])

    assert risk.cvar_estimate(alpha=0.20) == -10.0


def test_non_finite_net_pnl_is_not_added_to_risk_history():
    risk = RiskManager(gateway=None)
    risk.on_trade_close(float("nan"))

    assert list(risk.recent_pnls) == []
    assert risk.today_wins == 0
    assert risk.today_losses == 0
