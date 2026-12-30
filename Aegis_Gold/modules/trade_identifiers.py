"""MT5 identifier semantics and backward-compatible journal helpers."""

import csv
import os
import tempfile


IDENTIFIER_COLUMNS = (
    "order_ticket",
    "deal_ticket",
    "position_ticket",
    "position_id",
)


def normalize_ticket(value):
    """Return a positive integer ticket, or None when MT5 did not provide one."""
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if result > 0 else None


def execution_identifiers(result):
    """Read order and deal tickets from MqlTradeResult without conflating them."""
    return {
        "order_ticket": normalize_ticket(getattr(result, "order", None)),
        "deal_ticket": normalize_ticket(getattr(result, "deal", None)),
    }


def position_identifiers(position):
    """Read active position ticket and stable position identifier separately."""
    return {
        "position_ticket": normalize_ticket(getattr(position, "ticket", None)),
        "position_id": normalize_ticket(getattr(position, "identifier", None)),
    }


def entry_identifiers_from_deals(deals, entry_code):
    """Return order/deal tickets for the earliest entry deal in a position."""
    if not deals:
        return {"order_ticket": None, "deal_ticket": None}
    entries = [deal for deal in deals if getattr(deal, "entry", None) == entry_code]
    if not entries:
        return {"order_ticket": None, "deal_ticket": None}
    entry_deal = min(entries, key=lambda deal: getattr(deal, "time", 0))
    return {
        "order_ticket": normalize_ticket(getattr(entry_deal, "order", None)),
        "deal_ticket": normalize_ticket(getattr(entry_deal, "ticket", None)),
    }


def journal_row_matches(
    row,
    *,
    order_ticket=None,
    deal_ticket=None,
    position_ticket=None,
    position_id=None,
):
    """Match by explicit MT5 IDs, falling back to legacy trade_id as order ID.

    A populated identifier is authoritative: a mismatch must not fall back to
    another identifier and accidentally update a different trade.
    """
    for field, value in (
        ("order_ticket", order_ticket),
        ("deal_ticket", deal_ticket),
        ("position_ticket", position_ticket),
        ("position_id", position_id),
    ):
        stored = row.get(field)
        if stored not in (None, ""):
            return value is not None and str(stored) == str(value)
    legacy_order = row.get("trade_id")
    return order_ticket is not None and legacy_order not in (None, "") and str(legacy_order) == str(order_ticket)


def _atomic_rewrite(path, fieldnames, rows):
    parent = os.path.dirname(os.path.abspath(path))
    fd, temporary_path = tempfile.mkstemp(prefix="journal.", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as target:
            writer = csv.DictWriter(target, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary_path, path)
    except Exception:
        try:
            os.remove(temporary_path)
        except OSError:
            pass
        raise


def ensure_journal_identifier_columns(path):
    """Atomically add explicit ID columns while preserving legacy CSV columns."""
    if not os.path.exists(path):
        return False
    with open(path, "r", newline="", encoding="utf-8") as source:
        reader = csv.DictReader(source)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)
    missing = [name for name in IDENTIFIER_COLUMNS if name not in fieldnames]
    if not missing:
        return False
    fieldnames.extend(missing)
    _atomic_rewrite(path, fieldnames, rows)
    return True


def update_journal_position_identifiers(
    path,
    *,
    order_ticket,
    deal_ticket,
    position_ticket,
    position_id,
):
    """Backfill stable position references when an MT5 position is observed."""
    if not os.path.exists(path):
        return False
    with open(path, "r", newline="", encoding="utf-8") as source:
        reader = csv.DictReader(source)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)
    if not fieldnames:
        return False
    fieldnames.extend(name for name in IDENTIFIER_COLUMNS if name not in fieldnames)
    changed = False
    for row in rows:
        if journal_row_matches(row, order_ticket=order_ticket):
            row["order_ticket"] = str(order_ticket or "")
            row["deal_ticket"] = str(deal_ticket or "")
            row["position_ticket"] = str(position_ticket or "")
            row["position_id"] = str(position_id or "")
            changed = True
            break
    if not changed:
        return False
    _atomic_rewrite(path, fieldnames, rows)
    return True


def update_journal_close(
    path,
    *,
    order_ticket,
    deal_ticket,
    position_ticket,
    position_id,
    exit_fields,
):
    """Update one compatible journal entry by explicit IDs or legacy trade_id."""
    if not os.path.exists(path):
        return False
    with open(path, "r", newline="", encoding="utf-8") as source:
        reader = csv.DictReader(source)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)
    if not fieldnames:
        return False
    fieldnames.extend(name for name in IDENTIFIER_COLUMNS if name not in fieldnames)
    updated = False
    for row in rows:
        if journal_row_matches(
            row,
            order_ticket=order_ticket,
            deal_ticket=deal_ticket,
            position_ticket=position_ticket,
            position_id=position_id,
        ):
            row.update({key: str(value) for key, value in exit_fields.items()})
            row["order_ticket"] = str(order_ticket or "")
            row["deal_ticket"] = str(deal_ticket or "")
            row["position_ticket"] = str(position_ticket or "")
            row["position_id"] = str(position_id or "")
            updated = True
            break
    if not updated:
        return False
    _atomic_rewrite(path, fieldnames, rows)
    return True
