"""Persistence, restart recovery, delayed retry and corruption tests."""
import json
import pytest

from modules.pending_close_store import PendingCloseStore


def test_pending_close_survives_restart_and_retries_after_deadline(tmp_path):
    path = tmp_path / "pending_closes.json"
    store = PendingCloseStore(path, retry_delay_seconds=7)
    record = store.add(1234, 9876, "XAUUSD", now=100)
    assert record["record_id"] == "9876"
    assert store.due(now=100)[0]["position_ticket"] == 1234
    store.defer("9876", now=100)
    assert store.due(now=106) == []
    restarted = PendingCloseStore(path, retry_delay_seconds=7)
    assert restarted.load()[0]["attempts"] == 1
    assert restarted.due(now=107)[0]["position_id"] == 9876


def test_pending_close_is_removed_after_successful_reconciliation(tmp_path):
    store = PendingCloseStore(tmp_path / "pending.json")
    store.add(1234, 9876, "XAUUSD", now=100)
    assert store.remove("9876")
    assert store.load() == []
    assert not store.remove("9876")


def test_missing_position_id_is_durably_retained(tmp_path):
    store = PendingCloseStore(tmp_path / "pending.json")
    record = store.add(1234, None, "XAUUSD", now=100)
    assert record["record_id"] == "ticket:1234"
    assert store.load()[0]["position_id"] is None


def test_corrupt_state_raises_instead_of_becoming_empty(tmp_path):
    path = tmp_path / "pending.json"
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises((ValueError, json.JSONDecodeError)):
        PendingCloseStore(path).load()


def test_invalid_identity_is_rejected(tmp_path):
    store = PendingCloseStore(tmp_path / "pending.json")
    with pytest.raises(ValueError):
        store.add(0, 9876, "XAUUSD", now=100)
    with pytest.raises(ValueError):
        store.add(1234, 9876, "", now=100)
