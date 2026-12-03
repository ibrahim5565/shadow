from types import SimpleNamespace

from modules.trade_history import has_complete_trade_history


ENTRY = 0
EXIT = 1


def test_missing_history_is_not_a_closed_trade():
    assert not has_complete_trade_history(None, entry_code=ENTRY, exit_code=EXIT)
    assert not has_complete_trade_history([], entry_code=ENTRY, exit_code=EXIT)


def test_entry_only_history_is_incomplete():
    deals = [SimpleNamespace(entry=ENTRY)]
    assert not has_complete_trade_history(deals, entry_code=ENTRY, exit_code=EXIT)


def test_exit_only_history_is_incomplete():
    deals = [SimpleNamespace(entry=EXIT)]
    assert not has_complete_trade_history(deals, entry_code=ENTRY, exit_code=EXIT)


def test_entry_and_exit_history_is_complete():
    deals = [SimpleNamespace(entry=ENTRY), SimpleNamespace(entry=EXIT)]
    assert has_complete_trade_history(deals, entry_code=ENTRY, exit_code=EXIT)


def test_unexpected_history_object_fails_closed():
    assert not has_complete_trade_history([object()], entry_code=ENTRY, exit_code=EXIT)
