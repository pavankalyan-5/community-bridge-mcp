"""Nonprofit-scoped SQL. Every query filters on nonprofit_id (SEC-3). No business rules here."""

import json
import sqlite3
from typing import Any

_REQUEST_SELECT = (
    "SELECT r.*, p.id AS payment_id, p.recorded_by, p.recorded_at"
    " FROM assistance_requests r LEFT JOIN payments p ON p.request_id = r.id"
)


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def get_participant(conn: sqlite3.Connection, nonprofit_id: str, participant_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM participants WHERE nonprofit_id = ? AND id = ?", (nonprofit_id, participant_id)
    ).fetchone()


def search_participants(
    conn: sqlite3.Connection, nonprofit_id: str, query: str | None, limit: int
) -> list[sqlite3.Row]:
    sql = "SELECT * FROM participants WHERE nonprofit_id = ?"
    params: list[Any] = [nonprofit_id]
    if query:
        pattern = f"%{_escape_like(query)}%"
        sql += " AND (first_name LIKE ? ESCAPE '\\' OR last_name LIKE ? ESCAPE '\\')"
        params += [pattern, pattern]
    sql += " ORDER BY last_name, first_name LIMIT ?"
    params.append(limit)
    return conn.execute(sql, params).fetchall()


def get_fund(conn: sqlite3.Connection, nonprofit_id: str, fund_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM funds WHERE nonprofit_id = ? AND id = ?", (nonprofit_id, fund_id)).fetchone()


def list_funds(conn: sqlite3.Connection, nonprofit_id: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM funds WHERE nonprofit_id = ? ORDER BY name", (nonprofit_id,)).fetchall()


def get_request(conn: sqlite3.Connection, nonprofit_id: str, request_id: str) -> sqlite3.Row | None:
    return conn.execute(
        f"{_REQUEST_SELECT} WHERE r.nonprofit_id = ? AND r.id = ?", (nonprofit_id, request_id)
    ).fetchone()


def find_by_client_id(
    conn: sqlite3.Connection, nonprofit_id: str, created_by: str, client_request_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        f"{_REQUEST_SELECT} WHERE r.nonprofit_id = ? AND r.created_by = ? AND r.client_request_id = ?",
        (nonprofit_id, created_by, client_request_id),
    ).fetchone()


def insert_request(conn: sqlite3.Connection, *, row: dict[str, Any]) -> None:
    cols = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    conn.execute(f"INSERT INTO assistance_requests ({cols}) VALUES ({marks})", tuple(row.values()))


def insert_audit(
    conn: sqlite3.Connection,
    *,
    nonprofit_id: str,
    staff_id: str,
    action: str,
    request_id: str,
    at: str,
    details: dict[str, Any],
) -> None:
    conn.execute(
        "INSERT INTO audit_events (nonprofit_id, staff_id, action, request_id, at, details_json)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (nonprofit_id, staff_id, action, request_id, at, json.dumps(details, sort_keys=True)),
    )


def fund_balances(conn: sqlite3.Connection, nonprofit_id: str, fund_id: str | None = None) -> list[sqlite3.Row]:
    """Balances are derived from request statuses, never stored (spec §4 option 1)."""
    sql = (
        "SELECT f.id AS fund_id, f.name, f.allocation_cents,"
        " COALESCE(SUM(CASE WHEN r.status = 'Approved' THEN r.amount_cents END), 0) AS committed_cents,"
        " COALESCE(SUM(CASE WHEN r.status = 'Paid' THEN r.amount_cents END), 0) AS paid_cents,"
        " COALESCE(SUM(CASE WHEN r.status = 'Pending' THEN r.amount_cents END), 0) AS pending_cents"
        " FROM funds f LEFT JOIN assistance_requests r ON r.fund_id = f.id AND r.nonprofit_id = f.nonprofit_id"
        " WHERE f.nonprofit_id = ?"
    )
    params: list[Any] = [nonprofit_id]
    if fund_id is not None:
        sql += " AND f.id = ?"
        params.append(fund_id)
    sql += " GROUP BY f.id ORDER BY f.name"
    return conn.execute(sql, params).fetchall()


def set_decision(
    conn: sqlite3.Connection,
    nonprofit_id: str,
    request_id: str,
    *,
    new_status: str,
    staff_id: str,
    at: str,
    note: str | None,
) -> None:
    cur = conn.execute(
        "UPDATE assistance_requests SET status = ?, decided_by = ?, decided_at = ?, decision_note = ?"
        " WHERE id = ? AND nonprofit_id = ? AND status = 'Pending'",
        (new_status, staff_id, at, note, request_id, nonprofit_id),
    )
    if cur.rowcount != 1:
        raise RuntimeError(f"Decision guard failed for {request_id}")


def mark_paid(conn: sqlite3.Connection, nonprofit_id: str, request_id: str) -> None:
    cur = conn.execute(
        "UPDATE assistance_requests SET status = 'Paid' WHERE id = ? AND nonprofit_id = ? AND status = 'Approved'",
        (request_id, nonprofit_id),
    )
    if cur.rowcount != 1:
        raise RuntimeError(f"Payment guard failed for {request_id}")


def insert_payment(conn: sqlite3.Connection, *, row: dict[str, Any]) -> None:
    cols = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    conn.execute(f"INSERT INTO payments ({cols}) VALUES ({marks})", tuple(row.values()))


def list_requests(
    conn: sqlite3.Connection,
    nonprofit_id: str,
    *,
    status: str | None,
    fund_id: str | None,
    participant_id: str | None,
    limit: int,
    offset: int,
) -> tuple[list[sqlite3.Row], int]:
    where = ["r.nonprofit_id = ?"]
    params: list[Any] = [nonprofit_id]
    for column, value in (("r.status", status), ("r.fund_id", fund_id), ("r.participant_id", participant_id)):
        if value is not None:
            where.append(f"{column} = ?")
            params.append(value)
    clause = " AND ".join(where)
    total = conn.execute(f"SELECT count(*) FROM assistance_requests r WHERE {clause}", params).fetchone()[0]
    rows = conn.execute(
        f"{_REQUEST_SELECT} WHERE {clause} ORDER BY r.created_at DESC, r.rowid DESC LIMIT ? OFFSET ?",
        [*params, limit, offset],
    ).fetchall()
    return rows, total
