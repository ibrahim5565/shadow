"""MT5 identifiers stay distinct while old trade_id journals remain readable."""

import csv
from types import SimpleNamespace

from modules.trade_identifiers import (
    ensure_journal_identifier_columns,
    entry_identifiers_from_deals,
    execution_identifiers,
    journal_row_matches,
    position_identifiers,
    update_journal_close,
    update_journal_position_identifiers,
)


def test_mt5_order_deal_position_ticket_and_position_id_are_distinct():
    result = SimpleNamespace(order=41001, deal=52002)
    position = SimpleNamespace(ticket=63003, identifier=74004)
    assert execution_identifiers(result) == {"order_ticket": 41001, "deal_ticket": 52002}
    assert position_identifiers(position) == {"position_ticket": 63003, "position_id": 74004}


def test_entry_deal_links_order_and_deal_tickets():
    deals = [
        SimpleNamespace(entry=1, time=20, order=41001, ticket=52002),
        SimpleNamespace(entry=0, time=10, order=39000, ticket=50000),
    ]
    assert entry_identifiers_from_deals(deals, entry_code=1) == {
        "order_ticket": 41001, "deal_ticket": 52002,
    }


def test_legacy_trade_id_matches_order_ticket_when_new_columns_are_absent():
    row = {"trade_id": "41001", "symbol": "XAUUSD"}
    assert journal_row_matches(row, order_ticket=41001)
    assert not journal_row_matches(row, order_ticket=41002)


def test_populated_position_id_is_authoritative_when_order_column_is_absent():
    row = {"trade_id": "41001", "position_id": "74004"}
    assert journal_row_matches(row, order_ticket=41002, position_id=74004)
    assert not journal_row_matches(row, order_ticket=41001, position_id=84004)


def test_old_journal_schema_migrates_without_losing_legacy_trade_id(tmp_path):
    path = tmp_path / "journal.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["timestamp", "trade_id", "symbol"])
        writer.writeheader()
        writer.writerow({"timestamp": "2026-08-06T10:00:00Z", "trade_id": "41001", "symbol": "XAUUSD"})

    assert ensure_journal_identifier_columns(path) is True
    with path.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
        assert "trade_id" in reader.fieldnames
        assert all(name in reader.fieldnames for name in (
            "order_ticket", "deal_ticket", "position_ticket", "position_id"
        ))
    assert rows[0]["trade_id"] == "41001"
    assert rows[0]["symbol"] == "XAUUSD"


def test_position_and_close_updates_work_for_legacy_journal(tmp_path):
    path = tmp_path / "journal.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["timestamp", "trade_id", "symbol", "pnl_usd"])
        writer.writeheader()
        writer.writerow({"timestamp": "2026-08-06", "trade_id": "41001", "symbol": "XAUUSD"})

    assert update_journal_position_identifiers(
        path, order_ticket=41001, deal_ticket=52002,
        position_ticket=63003, position_id=74004,
    )
    assert update_journal_close(
        path,
        order_ticket=41001,
        deal_ticket=52002,
        position_ticket=63003,
        position_id=74004,
        exit_fields={"exit_price": "2501.25", "pnl_usd": "1.25"},
    )
    with path.open("r", newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert row["trade_id"] == "41001"
    assert row["order_ticket"] == "41001"
    assert row["deal_ticket"] == "52002"
    assert row["position_ticket"] == "63003"
    assert row["position_id"] == "74004"
    assert row["pnl_usd"] == "1.25"


def test_close_history_uses_position_id_and_keeps_order_ticket_for_legacy_records():
    import ast
    from pathlib import Path

    main_path = Path(__file__).resolve().parents[1] / "core" / "main.py"
    tree = ast.parse(main_path.read_text(encoding="utf-8"))
    process = next(
        node for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "process_closed_trade"
    )
    history_calls = [
        node for node in ast.walk(process)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "history_deals_get"
    ]
    assert len(history_calls) == 1
    position_arg = next(keyword.value for keyword in history_calls[0].keywords if keyword.arg == "position")
    assert isinstance(position_arg, ast.Name) and position_arg.id == "position_id"
    assert "risk.open_trade_times.pop(order_ticket, None)" in ast.unparse(process)
    assert "risk.clear_dynamic_tp_state(position_ticket)" in ast.unparse(process)
