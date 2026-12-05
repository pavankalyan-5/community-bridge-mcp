import sqlite3

import pytest

from community_bridge.cli import main
from community_bridge.db import connect, write_txn
from community_bridge.seed import reset_database

INSERT_REQUEST = (
    "INSERT INTO assistance_requests (id, nonprofit_id, participant_id, fund_id, purpose_category,"
    " amount_cents, status, created_by, created_at)"
    " VALUES (?, 'np_cb', 'par_cb_ana', 'fund_cb_esg', 'rent', ?, ?, 'cb_case_worker', '2026-12-05T00:00:00Z')"
)
INSERT_PAYMENT = (
    "INSERT INTO payments (id, nonprofit_id, request_id, amount_cents, recorded_by, recorded_at)"
    " VALUES (?, 'np_cb', ?, 30000, 'cb_finance', '2026-12-05T00:00:00Z')"
)


def count(conn, table):
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_reset_creates_seed(conn):
    assert {r["id"] for r in conn.execute("SELECT id FROM nonprofits")} == {"np_cb", "np_hr"}
    row = conn.execute("SELECT allocation_cents FROM funds WHERE id='fund_cb_esg'").fetchone()
    assert row["allocation_cents"] == 1_000_000
    small = conn.execute("SELECT allocation_cents FROM funds WHERE id='fund_cb_small'").fetchone()
    assert small["allocation_cents"] == 50_000
    assert count(conn, "staff") == 7
    assert count(conn, "participants") == 6
    assert count(conn, "assistance_requests") == 0
    ana = conn.execute("SELECT first_name, last_name, nonprofit_id FROM participants WHERE id='par_cb_ana'").fetchone()
    assert tuple(ana) == ("Ana", "Torres", "np_cb")


def test_reset_wipes_existing_data(db_file):  # AC-18
    c = connect(db_file)
    c.execute(INSERT_REQUEST, ("req_1", 30000, "Pending"))
    c.close()
    reset_database(db_file)
    c = connect(db_file)
    assert count(c, "assistance_requests") == 0
    c.close()


def test_schema_rejects_non_positive_amount(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(INSERT_REQUEST, ("req_1", 0, "Pending"))


def test_schema_rejects_unknown_status(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(INSERT_REQUEST, ("req_1", 100, "Cancelled"))


def test_payment_unique_per_request(conn):  # DB backstop for BR-5
    conn.execute(INSERT_REQUEST, ("req_1", 30000, "Paid"))
    conn.execute(INSERT_PAYMENT, ("pay_1", "req_1"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(INSERT_PAYMENT, ("pay_2", "req_1"))


def test_write_txn_rolls_back_on_error(conn):
    with pytest.raises(RuntimeError), write_txn(conn):
        conn.execute("UPDATE funds SET name='X' WHERE id='fund_cb_esg'")
        raise RuntimeError
    assert conn.execute("SELECT name FROM funds WHERE id='fund_cb_esg'").fetchone()[0] != "X"


def test_write_txn_commits(conn, db_file):
    with write_txn(conn):
        conn.execute("UPDATE funds SET name='Renamed' WHERE id='fund_cb_esg'")
    other = connect(db_file)
    assert other.execute("SELECT name FROM funds WHERE id='fund_cb_esg'").fetchone()[0] == "Renamed"
    other.close()


def test_cli_reset(tmp_path, monkeypatch):
    target = tmp_path / "x" / "cb.db"
    monkeypatch.setenv("COMMUNITY_BRIDGE_DB", str(target))
    assert main(["reset"]) == 0
    assert target.exists()
