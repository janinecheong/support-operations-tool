"""SQLite persistence for the VCycene Monday queue (standard-library sqlite3).

Tables:

* ``source_tickets``  - immutable copy of tickets.csv; every field stored verbatim.
* ``ticket_workflow`` - the editable workflow status for each ticket (ID-09).
* ``internal_notes``  - append-only internal notes, separate from the source note (ID-10).

Initialization inserts missing tickets only and never updates or deletes
existing records (ID-08). Triggers make source facts read-only and notes
append-only, so even a direct SQL mistake cannot overwrite them.

Note timestamps record the actual time of entry (UTC). They are unrelated to
the fixed scenario date used by the business rules (ID-11). Workflow status
and internal notes are never used as evidence by rules.py (ID-12).
"""

from __future__ import annotations

import csv
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator

import rules

PROJECT_DIR = Path(__file__).resolve().parent
CSV_PATH = PROJECT_DIR / "tickets.csv"
DEFAULT_DB_PATH = PROJECT_DIR / "monday_queue.db"  # *.db is excluded by .gitignore
DB_PATH_ENV = "MONDAY_QUEUE_DB"  # optional override, e.g. a disposable verification database

ORIGINAL_STATUSES = ("open", "waiting on us", "waiting on warehouse")
STATUSES = ORIGINAL_STATUSES + (rules.RESOLVED_STATUS,)  # ID-09

SOURCE_FIELDS = (
    "ticket_id", "opened", "customer", "country", "delivered", "firmware",
    "issue", "status", "last_reply_from", "last_reply_date", "notes",
)


class UnknownTicketError(ValueError):
    """The ticket ID does not exist in the database."""


class InvalidStatusError(ValueError):
    """The status is not one of the supported workflow statuses."""


class InvalidNoteError(ValueError):
    """The note is blank or not text."""


@dataclass(frozen=True)
class InternalNote:
    note_id: int
    ticket_id: str
    body: str
    created_at: str  # actual entry time, ISO 8601 UTC


@dataclass(frozen=True)
class TicketRecord:
    source: dict[str, str]  # original CSV fields, verbatim (status = original status)
    status: str  # current workflow status
    status_updated_at: str | None  # actual time of the last change; None = never changed


_STATUS_SQL = ", ".join(f"'{s}'" for s in STATUSES)

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS source_tickets (
    ticket_id       TEXT PRIMARY KEY,
    source_order    INTEGER NOT NULL,
    opened          TEXT NOT NULL,
    customer        TEXT NOT NULL,
    country         TEXT NOT NULL,
    delivered       TEXT NOT NULL,
    firmware        TEXT NOT NULL,
    issue           TEXT NOT NULL,
    original_status TEXT NOT NULL,
    last_reply_from TEXT NOT NULL,
    last_reply_date TEXT NOT NULL,
    original_note   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ticket_workflow (
    ticket_id  TEXT PRIMARY KEY REFERENCES source_tickets(ticket_id),
    status     TEXT NOT NULL CHECK (status IN ({_STATUS_SQL})),
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS internal_notes (
    note_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id  TEXT NOT NULL REFERENCES source_tickets(ticket_id),
    body       TEXT NOT NULL CHECK (length(trim(body)) > 0),
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_internal_notes_ticket ON internal_notes (ticket_id, note_id);

CREATE TRIGGER IF NOT EXISTS source_tickets_read_only BEFORE UPDATE ON source_tickets
BEGIN SELECT RAISE(ABORT, 'source ticket facts are read-only'); END;

CREATE TRIGGER IF NOT EXISTS source_tickets_no_delete BEFORE DELETE ON source_tickets
BEGIN SELECT RAISE(ABORT, 'source tickets cannot be deleted'); END;

CREATE TRIGGER IF NOT EXISTS ticket_workflow_no_delete BEFORE DELETE ON ticket_workflow
BEGIN SELECT RAISE(ABORT, 'workflow records cannot be deleted'); END;

CREATE TRIGGER IF NOT EXISTS internal_notes_no_update BEFORE UPDATE ON internal_notes
BEGIN SELECT RAISE(ABORT, 'internal notes are append-only'); END;

CREATE TRIGGER IF NOT EXISTS internal_notes_no_delete BEFORE DELETE ON internal_notes
BEGIN SELECT RAISE(ABORT, 'internal notes are append-only'); END;
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def resolve_db_path(override: str | os.PathLike | None = None) -> Path:
    """The database path: explicit override, else $MONDAY_QUEUE_DB, else the
    project default. Relative paths resolve against the project directory,
    not the current working directory."""
    raw = str(override) if override is not None else os.environ.get(DB_PATH_ENV, "")
    if not raw.strip():
        return DEFAULT_DB_PATH
    path = Path(raw.strip())
    return path if path.is_absolute() else PROJECT_DIR / path


@contextmanager
def _connect(db_path: str | os.PathLike) -> Iterator[sqlite3.Connection]:
    """Open a connection that is always closed afterwards."""
    conn = sqlite3.connect(db_path)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        yield conn
    finally:
        conn.close()


def read_source_rows(csv_path: str | os.PathLike = CSV_PATH) -> list[dict[str, str]]:
    """Read the original CSV (read-only) and validate its structure."""
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or ()) != SOURCE_FIELDS:
            raise ValueError(f"Unexpected CSV header: {reader.fieldnames}")
        rows = [dict(row) for row in reader]
    ids = [row["ticket_id"] for row in rows]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate ticket IDs in source CSV")
    for row in rows:
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f"{row.get('ticket_id')}: wrong number of fields")
        if row["status"] not in STATUSES:
            raise ValueError(f"{row['ticket_id']}: unsupported source status {row['status']!r}")
    return rows


def initialize_database(
    db_path: str | os.PathLike | None = None, csv_path: str | os.PathLike = CSV_PATH
) -> int:
    """Create the schema if needed and insert source tickets that are missing.

    Existing tickets, statuses and notes are never modified (ID-08).
    Returns the number of tickets inserted."""
    path = Path(db_path) if db_path is not None else resolve_db_path()
    rows = read_source_rows(csv_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    inserted = 0
    with _connect(path) as conn:
        conn.executescript(_SCHEMA)
        with conn:  # one transaction for all inserts
            for order, row in enumerate(rows, start=1):
                cur = conn.execute(
                    """INSERT INTO source_tickets (
                           ticket_id, source_order, opened, customer, country, delivered,
                           firmware, issue, original_status, last_reply_from,
                           last_reply_date, original_note)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT (ticket_id) DO NOTHING""",
                    (row["ticket_id"], order, row["opened"], row["customer"], row["country"],
                     row["delivered"], row["firmware"], row["issue"], row["status"],
                     row["last_reply_from"], row["last_reply_date"], row["notes"]),
                )
                inserted += cur.rowcount
                conn.execute(
                    """INSERT INTO ticket_workflow (ticket_id, status, updated_at)
                       VALUES (?, ?, NULL)
                       ON CONFLICT (ticket_id) DO NOTHING""",
                    (row["ticket_id"], row["status"]),
                )
    return inserted


def _source_dict(row: sqlite3.Row) -> dict[str, str]:
    return {
        "ticket_id": row["ticket_id"], "opened": row["opened"], "customer": row["customer"],
        "country": row["country"], "delivered": row["delivered"], "firmware": row["firmware"],
        "issue": row["issue"], "status": row["original_status"],
        "last_reply_from": row["last_reply_from"], "last_reply_date": row["last_reply_date"],
        "notes": row["original_note"],
    }


_SELECT_TICKETS = """
    SELECT s.*, w.status AS current_status, w.updated_at AS status_updated_at
    FROM source_tickets AS s JOIN ticket_workflow AS w USING (ticket_id)
"""


def list_source_rows(db_path: str | os.PathLike) -> list[dict[str, str]]:
    """Original source fields for every ticket, in source order."""
    with _connect(db_path) as conn:
        rows = conn.execute(_SELECT_TICKETS + " ORDER BY s.source_order, s.ticket_id").fetchall()
    return [_source_dict(r) for r in rows]


def load_tickets(db_path: str | os.PathLike) -> list[rules.Ticket]:
    """Tickets for rules.py: original source facts plus the current workflow
    status. ``notes`` is the original source note only; internal notes are
    never passed to the business rules (ID-12)."""
    with _connect(db_path) as conn:
        rows = conn.execute(_SELECT_TICKETS + " ORDER BY s.source_order, s.ticket_id").fetchall()
    tickets = []
    for r in rows:
        fields = _source_dict(r)
        fields["status"] = r["current_status"]
        tickets.append(rules.Ticket.from_row(fields))
    return tickets


def get_ticket_record(db_path: str | os.PathLike, ticket_id: str) -> TicketRecord:
    with _connect(db_path) as conn:
        row = conn.execute(_SELECT_TICKETS + " WHERE s.ticket_id = ?", (ticket_id,)).fetchone()
    if row is None:
        raise UnknownTicketError(f"Unknown ticket ID: {ticket_id!r}")
    return TicketRecord(_source_dict(row), row["current_status"], row["status_updated_at"])


def update_status(
    db_path: str | os.PathLike,
    ticket_id: str,
    status: str,
    now: Callable[[], str] = _utc_now,
) -> None:
    """Change one ticket's workflow status. Does not alter source facts."""
    if status not in STATUSES:
        raise InvalidStatusError(f"Unsupported status: {status!r}")
    with _connect(db_path) as conn:
        with conn:
            cur = conn.execute(
                "UPDATE ticket_workflow SET status = ?, updated_at = ? WHERE ticket_id = ?",
                (status, now(), ticket_id),
            )
            if cur.rowcount != 1:
                raise UnknownTicketError(f"Unknown ticket ID: {ticket_id!r}")


def add_note(
    db_path: str | os.PathLike,
    ticket_id: str,
    body: str,
    now: Callable[[], str] = _utc_now,
) -> InternalNote:
    """Append an internal note. Leading/trailing whitespace is trimmed;
    blank notes are rejected."""
    if not isinstance(body, str) or not body.strip():
        raise InvalidNoteError("Note is blank")
    text = body.strip()
    with _connect(db_path) as conn:
        with conn:
            if conn.execute("SELECT 1 FROM source_tickets WHERE ticket_id = ?", (ticket_id,)).fetchone() is None:
                raise UnknownTicketError(f"Unknown ticket ID: {ticket_id!r}")
            created_at = now()
            cur = conn.execute(
                "INSERT INTO internal_notes (ticket_id, body, created_at) VALUES (?, ?, ?)",
                (ticket_id, text, created_at),
            )
    return InternalNote(cur.lastrowid, ticket_id, text, created_at)


def list_notes(db_path: str | os.PathLike, ticket_id: str) -> list[InternalNote]:
    """Internal notes for one ticket in insertion order."""
    with _connect(db_path) as conn:
        if conn.execute("SELECT 1 FROM source_tickets WHERE ticket_id = ?", (ticket_id,)).fetchone() is None:
            raise UnknownTicketError(f"Unknown ticket ID: {ticket_id!r}")
        rows = conn.execute(
            "SELECT note_id, ticket_id, body, created_at FROM internal_notes "
            "WHERE ticket_id = ? ORDER BY note_id",
            (ticket_id,),
        ).fetchall()
    return [InternalNote(r["note_id"], r["ticket_id"], r["body"], r["created_at"]) for r in rows]
