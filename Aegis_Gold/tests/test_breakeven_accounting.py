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


def test_negative_close_counts_as_loss():
    risk = RiskManager(gateway=None)

    risk.on_trade_close(-1.0)

    assert risk.consecutive_losses == 1
    assert risk.today_wins == 0
    assert risk.today_losses == 1
