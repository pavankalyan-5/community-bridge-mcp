"""Shared test helpers (kept out of production code)."""

import pytest

from community_bridge.errors import AppError, ErrorCode
from community_bridge.identity import Caller, resolve_caller
from community_bridge.services import create_request


def as_staff(conn, staff_id: str) -> Caller:
    return resolve_caller(conn, staff_id)


def new_request(
    conn,
    staff: str = "cb_case_worker",
    *,
    amount: str = "300.00",
    fund_id: str = "fund_cb_esg",
    participant_id: str = "par_cb_ana",
    purpose_category: str = "rent",
    **kw,
) -> str:
    result = create_request(
        conn,
        as_staff(conn, staff),
        participant_id=participant_id,
        fund_id=fund_id,
        purpose_category=purpose_category,
        amount=amount,
        **kw,
    )
    return result.request.id


def snapshot(conn) -> tuple:
    """Every business row, for asserting 'no state change' (BR-8)."""
    tables = ("assistance_requests", "payments", "audit_events")
    return tuple(
        tuple(sorted(tuple(r) for r in conn.execute(f"SELECT * FROM {t}").fetchall())) for t in tables
    )


def expect_error(code: ErrorCode, fn, *args, **kw) -> AppError:
    with pytest.raises(AppError) as e:
        fn(*args, **kw)
    assert e.value.code is code, f"expected {code}, got {e.value.code}: {e.value.message}"
    return e.value
