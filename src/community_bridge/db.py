"""SQLite schema, connections and the write-transaction helper (spec §5.7, §6)."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA_SQL = """
CREATE TABLE nonprofits (
    id   TEXT PRIMARY KEY,
    name TEXT NOT NULL
);

CREATE TABLE staff (
    id           TEXT PRIMARY KEY,
    nonprofit_id TEXT NOT NULL REFERENCES nonprofits(id),
    display_name TEXT NOT NULL,
    role         TEXT NOT NULL CHECK (role IN ('case_worker', 'program_manager', 'finance')),
    UNIQUE (id, nonprofit_id)
);

CREATE TABLE participants (
    id           TEXT PRIMARY KEY,
    nonprofit_id TEXT NOT NULL REFERENCES nonprofits(id),
    first_name   TEXT NOT NULL,
    last_name    TEXT NOT NULL,
    city         TEXT NOT NULL,
    UNIQUE (id, nonprofit_id)
);

CREATE TABLE funds (
    id               TEXT PRIMARY KEY,
    nonprofit_id     TEXT NOT NULL REFERENCES nonprofits(id),
    name             TEXT NOT NULL,
    allocation_cents INTEGER NOT NULL CHECK (allocation_cents > 0),
    UNIQUE (id, nonprofit_id)
);

-- Composite foreign keys make cross-nonprofit references impossible at the DB level (SEC-3 backstop).
CREATE TABLE assistance_requests (
    id                TEXT PRIMARY KEY,
    nonprofit_id      TEXT NOT NULL REFERENCES nonprofits(id),
    participant_id    TEXT NOT NULL,
    fund_id           TEXT NOT NULL,
    purpose_category  TEXT NOT NULL CHECK (purpose_category IN ('rent', 'utilities', 'transportation', 'other')),
    description       TEXT,
    amount_cents      INTEGER NOT NULL CHECK (amount_cents > 0),
    status            TEXT NOT NULL CHECK (status IN ('Pending', 'Approved', 'Rejected', 'Paid')),
    client_request_id TEXT,
    created_by        TEXT NOT NULL,
    created_at        TEXT NOT NULL,
    decided_by        TEXT,
    decided_at        TEXT,
    decision_note     TEXT,
    UNIQUE (created_by, client_request_id),
    UNIQUE (id, nonprofit_id),
    FOREIGN KEY (participant_id, nonprofit_id) REFERENCES participants(id, nonprofit_id),
    FOREIGN KEY (fund_id, nonprofit_id) REFERENCES funds(id, nonprofit_id),
    FOREIGN KEY (created_by, nonprofit_id) REFERENCES staff(id, nonprofit_id),
    FOREIGN KEY (decided_by, nonprofit_id) REFERENCES staff(id, nonprofit_id)
);
CREATE INDEX idx_requests_np_created ON assistance_requests (nonprofit_id, created_at);
CREATE INDEX idx_requests_fund_status ON assistance_requests (fund_id, status);

-- UNIQUE(request_id) is the DB-level guard against paying a request twice (BR-5 backstop).
CREATE TABLE payments (
    id           TEXT PRIMARY KEY,
    nonprofit_id TEXT NOT NULL,
    request_id   TEXT NOT NULL UNIQUE,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    recorded_by  TEXT NOT NULL,
    recorded_at  TEXT NOT NULL,
    FOREIGN KEY (request_id, nonprofit_id) REFERENCES assistance_requests(id, nonprofit_id),
    FOREIGN KEY (recorded_by, nonprofit_id) REFERENCES staff(id, nonprofit_id)
);

CREATE TABLE audit_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    nonprofit_id TEXT NOT NULL REFERENCES nonprofits(id),
    staff_id     TEXT NOT NULL REFERENCES staff(id),
    action       TEXT NOT NULL,
    request_id   TEXT NOT NULL REFERENCES assistance_requests(id),
    at           TEXT NOT NULL,
    details_json TEXT NOT NULL
);
"""


def connect(path: Path) -> sqlite3.Connection:
    """Open a connection in autocommit mode; all writes go through write_txn()."""
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


@contextmanager
def write_txn(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """BEGIN IMMEDIATE takes SQLite's single write lock before any read, so check-then-write is atomic."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)
