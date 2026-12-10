"""Persistence tests for database.py, using isolated project-local test databases.

These tests prove persistence across closed and reopened database
connections. They are not proof of browser-refresh persistence, which is
verified separately.
"""

import csv
import hashlib
import sqlite3
from collections import Counter
from datetime import datetime, timezone

import pytest

import database
import rules
from database import (
    CSV_PATH, STATUSES, InvalidNoteError, InvalidStatusError, UnknownTicketError,
    add_note, get_ticket_record, initialize_database, list_notes, list_source_rows,
    load_tickets, update_status,
)

EXPECTED_ORDER = [
    "T-104", "T-110", "T-108", "T-109", "T-102", "T-112",
    "T-101", "T-105", "T-103", "T-107", "T-106", "T-111",
]


def csv_rows():
    with CSV_PATH.open(newline="", encoding="utf-8") as f:
        return [dict(row) for row in csv.DictReader(f)]


def csv_hash():
    return hashlib.sha256(CSV_PATH.read_bytes()).hexdigest()


def raw_query(db, sql, params=()):
    """Read through a brand-new connection, independent of database.py."""
    conn = sqlite3.connect(db)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def statuses(db):
    return {t.ticket_id: t.status for t in load_tickets(db)}


def note_count(db):
    return raw_query(db, "SELECT COUNT(*) FROM internal_notes")[0][0]


# 1. Initial creation -------------------------------------------------------


def test_initial_creation_loads_all_twelve_tickets(workdir):
    path = workdir / "nested" / "queue.db"
    assert initialize_database(path) == 12
    assert path.exists()
    assert len(load_tickets(path)) == 12


# 2. Source fields ----------------------------------------------------------


def test_all_original_source_fields_preserved_verbatim(db):
    assert list_source_rows(db) == csv_rows()


# 3. Identity ---------------------------------------------------------------


def test_unique_ids_and_separate_t101_t109(db):
    ids = [t.ticket_id for t in load_tickets(db)]
    assert ids == [f"T-{n}" for n in range(101, 113)]
    t101, t109 = get_ticket_record(db, "T-101"), get_ticket_record(db, "T-109")
    assert t101.source["customer"] == t109.source["customer"] == "Maya Okafor"
    assert t101.source["issue"] != t109.source["issue"]
    assert t101.source["opened"] == "2026-09-28" and t109.source["opened"] == "2026-09-30"


# 4–6. Safe re-initialization -------------------------------------------------


def test_repeated_initialization_creates_no_duplicates(db):
    assert initialize_database(db) == 0
    assert initialize_database(db) == 0
    assert raw_query(db, "SELECT COUNT(*) FROM source_tickets")[0][0] == 12
    assert raw_query(db, "SELECT COUNT(*) FROM ticket_workflow")[0][0] == 12


def test_initialization_does_not_overwrite_status(db):
    update_status(db, "T-104", "resolved")
    initialize_database(db)
    assert get_ticket_record(db, "T-104").status == "resolved"


def test_initialization_does_not_overwrite_notes(db):
    add_note(db, "T-101", "Called the customer back.")
    initialize_database(db)
    assert [n.body for n in list_notes(db, "T-101")] == ["Called the customer back."]


def test_initialization_seeds_only_missing_tickets(workdir):
    rows = csv_rows()
    partial = workdir / "partial.csv"
    with partial.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=database.SOURCE_FIELDS)
        writer.writeheader()
        writer.writerows(rows[:11])
    path = workdir / "seed.db"
    assert initialize_database(path, partial) == 11
    update_status(path, "T-101", "resolved")
    assert initialize_database(path) == 1
    assert get_ticket_record(path, "T-101").status == "resolved"
    assert get_ticket_record(path, "T-112").status == "open"
    assert list_source_rows(path) == rows


# 7–9. Status updates ---------------------------------------------------------


def test_status_update(db):
    update_status(db, "T-102", "waiting on us", now=lambda: "2026-12-01T09:00:00+00:00")
    record = get_ticket_record(db, "T-102")
    assert record.status == "waiting on us"
    assert record.status_updated_at == "2026-12-01T09:00:00+00:00"
    assert record.source["status"] == "open"  # original status preserved


def test_status_persists_across_reopened_connections(db):
    update_status(db, "T-110", "resolved")
    assert raw_query(db, "SELECT status FROM ticket_workflow WHERE ticket_id = ?", ("T-110",)) == [("resolved",)]
    assert statuses(db)["T-110"] == "resolved"


@pytest.mark.parametrize("bad_status", ["closed", "Resolved", "RESOLVED", " open", "", "pending"])
def test_invalid_status_rejected_without_change(db, bad_status):
    before = statuses(db)
    with pytest.raises(InvalidStatusError):
        update_status(db, "T-101", bad_status)
    assert statuses(db) == before


def test_unknown_ticket_rejected_without_change(db):
    before = statuses(db)
    with pytest.raises(UnknownTicketError):
        update_status(db, "T-999", "resolved")
    with pytest.raises(UnknownTicketError):
        add_note(db, "T-999", "Should not be stored.")
    with pytest.raises(UnknownTicketError):
        list_notes(db, "T-999")
    with pytest.raises(UnknownTicketError):
        get_ticket_record(db, "t-101")
    assert statuses(db) == before
    assert note_count(db) == 0


def test_all_approved_statuses_accepted(db):
    for status in STATUSES:
        update_status(db, "T-107", status)
        assert get_ticket_record(db, "T-107").status == status


# 10–13. Notes ----------------------------------------------------------------


def test_add_note(db):
    note = add_note(db, "T-105", "  Asked warehouse for an update.  ", now=lambda: "2026-12-01T10:00:00+00:00")
    assert note.body == "Asked warehouse for an update."
    assert note.ticket_id == "T-105"
    assert list_notes(db, "T-105") == [note]


def test_multiple_notes_preserved_in_insertion_order(db):
    same_time = lambda: "2026-12-01T10:00:00+00:00"  # noqa: E731
    for body in ("First.", "Second.", "Third."):
        add_note(db, "T-101", body, now=same_time)
    assert [n.body for n in list_notes(db, "T-101")] == ["First.", "Second.", "Third."]


@pytest.mark.parametrize("blank", ["", "   ", "\n\t  \n"])
def test_blank_notes_rejected(db, blank):
    with pytest.raises(InvalidNoteError):
        add_note(db, "T-101", blank)
    assert note_count(db) == 0


def test_note_timestamp_is_actual_utc_entry_time(db):
    note = add_note(db, "T-103", "Timestamp check.")
    stamp = datetime.fromisoformat(note.created_at)
    assert stamp.tzinfo is not None and stamp.utcoffset() == timezone.utc.utcoffset(None)


def test_original_source_note_preserved_after_internal_notes(db):
    original = "Two earlier tickets were closed with 'restart the unit'."
    add_note(db, "T-101", "Internal follow-up.")
    assert get_ticket_record(db, "T-101").source["notes"] == original
    t101 = next(t for t in load_tickets(db) if t.ticket_id == "T-101")
    assert t101.notes == original


# 14–15. Isolation and reopening ------------------------------------------------


def test_changes_are_isolated_to_one_ticket(db):
    before = {t.ticket_id: t for t in load_tickets(db)}
    update_status(db, "T-101", "waiting on us")
    add_note(db, "T-101", "Only for T-101.")
    after = {t.ticket_id: t for t in load_tickets(db)}
    assert list_notes(db, "T-109") == []
    for tid in before:
        if tid != "T-101":
            assert after[tid] == before[tid]
    assert after["T-101"].status == "waiting on us"


def test_notes_persist_across_reopened_connections(db):
    add_note(db, "T-104", "Photos forwarded.")
    add_note(db, "T-104", "Carrier contacted.")
    rows = raw_query(db, "SELECT ticket_id, body FROM internal_notes ORDER BY note_id")
    assert rows == [("T-104", "Photos forwarded."), ("T-104", "Carrier contacted.")]


# 16. Source CSV ----------------------------------------------------------------


def test_original_csv_unchanged(workdir):
    before = csv_hash()
    path = workdir / "csv-check.db"
    initialize_database(path)
    update_status(path, "T-101", "resolved")
    add_note(path, "T-101", "Note.")
    initialize_database(path)
    assert csv_hash() == before


# 17–20. Integration with rules.py ---------------------------------------------


def test_queue_from_database_matches_baseline(db):
    queue = rules.prioritize(load_tickets(db))
    assert [a.ticket.ticket_id for a in queue] == EXPECTED_ORDER
    tiers = Counter(a.priority for a in queue)
    assert (tiers[rules.P1], tiers[rules.P2], tiers[rules.P3], tiers[rules.P4]) == (2, 6, 4, 0)
    states = Counter(a.response.state for a in queue)
    assert states[rules.OVERDUE] == 5
    assert states[rules.DUE_TODAY] == 5
    assert states[rules.NO_OUTSTANDING_REPLY] == 2
    assert states[rules.NOT_YET_DUE] == 0


def _assessment_facts(a):
    return (a.reasons, a.policy_risks, a.response, a.refund, a.carrier_claim, a.commitment, a.priority)


def test_resolving_does_not_satisfy_policy_obligations(db):
    before = {a.ticket.ticket_id: a for a in rules.prioritize(load_tickets(db))}
    for tid in before:
        update_status(db, tid, "resolved")
    after = {a.ticket.ticket_id: a for a in rules.prioritize(load_tickets(db))}
    for tid in before:
        assert _assessment_facts(after[tid]) == _assessment_facts(before[tid])
    assert after["T-104"].carrier_claim.unresolved  # no claim filed
    assert after["T-110"].commitment.missed  # replacement not allocated or shipped
    assert after["T-105"].refund.payment_blocked  # no warehouse confirmation, no payment
    assert not after["T-105"].refund.warehouse_confirmed
    assert after["T-101"].refund.managerial_authorization_needed
    assert not after["T-101"].refund.managerial_authorization_recorded  # no exception authorized
    assert after["T-102"].response.state == rules.OVERDUE  # no reply sent
    assert rules.active_queue(after.values()) == []


def test_internal_notes_are_not_operational_evidence(db):
    before = {a.ticket.ticket_id: a for a in rules.prioritize(load_tickets(db))}
    add_note(db, "T-105", "Warehouse confirmed receipt of the returned unit.")
    add_note(db, "T-104", "Carrier claim was filed on Oct 5.")
    add_note(db, "T-110", "Replacement shipped today.")
    add_note(db, "T-101", "Manager authorized the refund exception.")
    add_note(db, "T-102", "Replied to the customer.")
    after = {a.ticket.ticket_id: a for a in rules.prioritize(load_tickets(db))}
    for tid in before:
        assert _assessment_facts(after[tid]) == _assessment_facts(before[tid])
    assert after["T-105"].ticket.notes == "Warehouse has not confirmed receipt. Refund on hold."


def test_resolved_ticket_remains_available_for_inspection(db):
    update_status(db, "T-105", "resolved")
    queue = rules.prioritize(load_tickets(db))
    assert "T-105" in [a.ticket.ticket_id for a in queue]
    assert "T-105" not in [a.ticket.ticket_id for a in rules.active_queue(queue)]
    t105 = next(a for a in queue if a.ticket.ticket_id == "T-105")
    assert t105.policy_risks
    assert get_ticket_record(db, "T-105").status == "resolved"


# Additional safeguards ---------------------------------------------------------


def test_source_facts_and_notes_protected_against_direct_sql(db):
    add_note(db, "T-101", "Original note text.")
    conn = sqlite3.connect(db)
    try:
        for sql in (
            "UPDATE source_tickets SET issue = 'changed' WHERE ticket_id = 'T-101'",
            "DELETE FROM source_tickets WHERE ticket_id = 'T-101'",
            "DELETE FROM ticket_workflow WHERE ticket_id = 'T-101'",
            "UPDATE internal_notes SET body = 'changed'",
            "DELETE FROM internal_notes",
        ):
            with pytest.raises(sqlite3.DatabaseError):
                conn.execute(sql)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE ticket_workflow SET status = 'closed' WHERE ticket_id = 'T-101'")
    finally:
        conn.close()
    assert list_source_rows(db) == csv_rows()
    assert [n.body for n in list_notes(db, "T-101")] == ["Original note text."]


def test_db_path_resolution(monkeypatch):
    monkeypatch.delenv(database.DB_PATH_ENV, raising=False)
    assert database.resolve_db_path() == database.DEFAULT_DB_PATH
    assert database.DEFAULT_DB_PATH.parent == database.PROJECT_DIR
    assert database.DEFAULT_DB_PATH.suffix == ".db"  # covered by the *.db rule in .gitignore
    monkeypatch.setenv(database.DB_PATH_ENV, "manual_check.db")
    assert database.resolve_db_path() == database.PROJECT_DIR / "manual_check.db"
