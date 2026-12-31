"""Tests for partial MT5 fills, deal-ID deduplication and all cash costs."""
from types import SimpleNamespace
import pytest
from modules.trade_history import reconcile_position_deals


def d(ticket, entry, kind, volume, price, time, profit=0, commission=0, swap=0, fee=0):
    return SimpleNamespace(ticket=ticket, entry=entry, type=kind, volume=volume,
        price=price, time=time, profit=profit, commission=commission, swap=swap, fee=fee, comment="SL")


def test_partial_fills_weight_prices_and_sum_profit_commission_swap_fee():
    deals=[d(1,0,0,.4,2000,10,commission=-.2),d(2,0,0,.6,2010,12,commission=-.3),
           d(3,1,1,.5,2020,20,profit=5,commission=-.25,swap=-.1,fee=-.05),
           d(4,1,1,.5,2030,25,profit=6,commission=-.25,swap=-.1,fee=-.05)]
    r=reconcile_position_deals(deals,entry_code=0,exit_code=1,buy_code=0,sell_code=1)
    assert r["entry_price"] == pytest.approx(2006)
    assert r["exit_price"] == pytest.approx(2025)
    assert r["net_profit"] == pytest.approx(9.7)
    assert (r["commission"],r["swap"],r["fee"]) == pytest.approx((-1,-.2,-.1))
    assert r["duration_sec"] == pytest.approx(15)


def test_duplicate_deal_id_is_counted_once():
    a=d(1,0,0,1,2000,10,commission=-.1)
    b=d(2,1,1,1,2010,20,profit=10,fee=-.2)
    r=reconcile_position_deals([a,a,b],entry_code=0,exit_code=1,buy_code=0,sell_code=1)
    assert r["net_profit"] == pytest.approx(9.7)
    assert r["deal_ids"] == (1,2)


def test_conflicting_duplicate_deal_id_fails_closed():
    with pytest.raises(ValueError,match="conflicting"):
        reconcile_position_deals([d(1,0,0,1,2000,10),d(1,0,0,1,2001,10),d(2,1,1,1,2010,20)],
            entry_code=0,exit_code=1,buy_code=0,sell_code=1)


def test_volume_mismatch_fails_closed():
    with pytest.raises(ValueError,match="volumes do not reconcile"):
        reconcile_position_deals([d(1,0,0,1,2000,10),d(2,1,1,.5,2010,20)],
            entry_code=0,exit_code=1,buy_code=0,sell_code=1)
