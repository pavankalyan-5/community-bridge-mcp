import pytest

from community_bridge.errors import AppError, ErrorCode
from community_bridge.identity import Action, Role, authorize, resolve_caller


def test_resolve_known_staff(conn):
    c = resolve_caller(conn, "cb_manager")
    assert (c.staff_id, c.role, c.nonprofit_id, c.nonprofit_name) == (
        "cb_manager", Role.PROGRAM_MANAGER, "np_cb", "Community Bridge"
    )


@pytest.mark.parametrize("sid", [None, "", "nobody", "CB_MANAGER", "cb_manager' OR '1'='1"])
def test_resolve_rejects_missing_or_unknown(conn, sid):  # AC-13, SEC-1
    with pytest.raises(AppError) as e:
        resolve_caller(conn, sid)
    assert e.value.code is ErrorCode.UNAUTHENTICATED
    if sid:
        assert sid not in e.value.message


@pytest.mark.parametrize(
    "sid,action,allowed",
    [
        ("cb_case_worker", Action.CREATE_REQUEST, True),
        ("cb_case_worker", Action.DECIDE_REQUEST, False),
        ("cb_case_worker", Action.RECORD_PAYMENT, False),
        ("cb_manager", Action.CREATE_REQUEST, False),
        ("cb_manager", Action.DECIDE_REQUEST, True),
        ("cb_manager", Action.RECORD_PAYMENT, False),
        ("cb_finance", Action.CREATE_REQUEST, False),
        ("cb_finance", Action.DECIDE_REQUEST, False),
        ("cb_finance", Action.RECORD_PAYMENT, True),
        *[(s, Action.READ, True) for s in ("cb_case_worker", "cb_manager", "cb_finance")],
    ],
)
def test_authorize_matrix(conn, sid, action, allowed):  # AC-11, SEC-2
    caller = resolve_caller(conn, sid)
    if allowed:
        authorize(caller, action)
    else:
        with pytest.raises(AppError) as e:
            authorize(caller, action)
        assert e.value.code is ErrorCode.FORBIDDEN
