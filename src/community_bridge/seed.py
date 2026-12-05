"""Synthetic seed data and the reset command (NFR-2). All names are fictional."""

import logging
from pathlib import Path

from .db import connect, init_schema, write_txn

log = logging.getLogger(__name__)

NONPROFITS = [
    ("np_cb", "Community Bridge"),
    ("np_hr", "Harbor Relief Network"),
]

STAFF = [
    ("cb_case_worker", "np_cb", "Maria Lopez", "case_worker"),
    ("cb_manager", "np_cb", "James Okafor", "program_manager"),
    ("cb_manager_2", "np_cb", "Dana Whitfield", "program_manager"),
    ("cb_finance", "np_cb", "Priya Raman", "finance"),
    ("hr_case_worker", "np_hr", "Tomas Ruiz", "case_worker"),
    ("hr_manager", "np_hr", "Grace Lin", "program_manager"),
    ("hr_finance", "np_hr", "Omar Haddad", "finance"),
]

FUNDS = [
    ("fund_cb_esg", "np_cb", "Emergency Rent & Utilities", 1_000_000),
    ("fund_cb_small", "np_cb", "Transportation Micro-Fund", 50_000),
    ("fund_hr_general", "np_hr", "General Relief", 500_000),
    ("fund_hr_utility", "np_hr", "Utility Assistance", 200_000),
]

PARTICIPANTS = [
    ("par_cb_ana", "np_cb", "Ana", "Torres", "Springfield"),
    ("par_cb_ben", "np_cb", "Ben", "Carter", "Springfield"),
    ("par_cb_chloe", "np_cb", "Chloe", "Nguyen", "Riverton"),
    ("par_hr_dev", "np_hr", "Dev", "Patel", "Bayside"),
    ("par_hr_ella", "np_hr", "Ella", "Brooks", "Bayside"),
    ("par_hr_finn", "np_hr", "Finn", "Murphy", "Port Haven"),
]


def reset_database(path: Path) -> None:
    """Delete the database file (and WAL side files), recreate the schema and load seed data."""
    path = Path(path)
    for suffix in ("", "-wal", "-shm"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    try:
        init_schema(conn)
        with write_txn(conn):
            conn.executemany("INSERT INTO nonprofits (id, name) VALUES (?, ?)", NONPROFITS)
            conn.executemany(
                "INSERT INTO staff (id, nonprofit_id, display_name, role) VALUES (?, ?, ?, ?)", STAFF
            )
            conn.executemany(
                "INSERT INTO funds (id, nonprofit_id, name, allocation_cents) VALUES (?, ?, ?, ?)", FUNDS
            )
            conn.executemany(
                "INSERT INTO participants (id, nonprofit_id, first_name, last_name, city) VALUES (?, ?, ?, ?, ?)",
                PARTICIPANTS,
            )
    finally:
        conn.close()
    log.info("Database reset with seed data at %s", path)
