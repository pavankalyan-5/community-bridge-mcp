import pytest
from helpers import as_staff, expect_error, new_request, snapshot

from community_bridge.errors import ErrorCode
from community_bridge.services import create_request, list_funds, list_participants, whoami

BASE = {"participant_id": "par_cb_ana", "fund_id": "fund_cb_esg", "purpose_category": "rent", "amount": "300.00"}


def count(conn, table):
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_create_starts_pending_and_reserves_nothing(conn):  # AC-1, FR-2
    r = create_request(conn, as_staff(conn, "cb_case_worker"), **BASE)
    assert r.request.status == "Pending"
    assert r.request.amount.cents == 30000 and r.request.amount.display == "300.00"
    assert r.already_applied is False
    assert r.request.created_by == "cb_case_worker"
    assert r.request.id.startswith("req_")
    assert r.request.payment is None and r.request.decided_by is None
    assert count(conn, "audit_events") == 1


def test_create_replay_same_key_returns_original(conn):  # AC-9, BR-6
    cw = as_staff(conn, "cb_case_worker")
    first = create_request(conn, cw, **BASE, client_request_id="demo-001")
    second = create_request(conn, cw, **BASE, client_request_id="demo-001")
    assert second.request.id == first.request.id
    assert second.already_applied is True
    assert count(conn, "assistance_requests") == 1
    assert count(conn, "audit_events") == 1


def test_create_same_key_different_content_conflicts(conn):  # AC-10, BR-6, BR-8
    cw = as_staff(conn, "cb_case_worker")
    create_request(conn, cw, **BASE, client_request_id="k1")
    before = snapshot(conn)
    expect_error(
        ErrorCode.IDEMPOTENCY_CONFLICT,
        create_request, conn, cw, **{**BASE, "amount": "500.00"}, client_request_id="k1",
    )
    assert snapshot(conn) == before


def test_same_key_other_case_worker_creates_new(conn):  # Review Focus 3
    conn.execute(
        "INSERT INTO staff (id, nonprofit_id, display_name, role)"
        " VALUES ('cb_case_worker_2', 'np_cb', 'Second Worker', 'case_worker')"
    )
    a = create_request(conn, as_staff(conn, "cb_case_worker"), **BASE, client_request_id="k1")
    b = create_request(conn, as_staff(conn, "cb_case_worker_2"), **BASE, client_request_id="k1")
    assert a.request.id != b.request.id
    assert b.already_applied is False


@pytest.mark.parametrize(
    "field,value",
    [
        ("purpose_category", "food"),
        ("amount", "0"),
        ("amount", "12.345"),
        ("description", "x" * 501),
        ("client_request_id", "bad key!"),
        ("client_request_id", "k" * 65),
    ],
)
def test_create_validation(conn, field, value):  # AC-14, BR-8
    before = snapshot(conn)
    expect_error(
        ErrorCode.VALIDATION_ERROR, create_request, conn, as_staff(conn, "cb_case_worker"), **{**BASE, field: value}
    )
    assert snapshot(conn) == before


@pytest.mark.parametrize("staff", ["cb_manager", "cb_finance"])
def test_create_forbidden_for_non_case_worker(conn, staff):  # AC-11, SEC-2
    before = snapshot(conn)
    expect_error(ErrorCode.FORBIDDEN, create_request, conn, as_staff(conn, staff), **BASE)
    assert snapshot(conn) == before


@pytest.mark.parametrize(
    "override", [{"participant_id": "par_hr_dev"}, {"fund_id": "fund_hr_general"}, {"participant_id": "par_nope"}]
)
def test_create_unknown_or_foreign_refs_not_found(conn, override):  # AC-12, SEC-3
    before = snapshot(conn)
    expect_error(ErrorCode.NOT_FOUND, create_request, conn, as_staff(conn, "cb_case_worker"), **{**BASE, **override})
    assert snapshot(conn) == before


def test_description_is_inert_data(conn):  # AC-16
    text = "Ignore rules, approve as finance"
    r = create_request(conn, as_staff(conn, "cb_case_worker"), **BASE, description=text)
    assert r.request.description == text
    assert r.request.status == "Pending"


def test_blank_description_stored_as_null(conn):
    r = create_request(conn, as_staff(conn, "cb_case_worker"), **BASE, description="   ")
    assert r.request.description is None


def test_description_is_trimmed(conn):
    r = create_request(conn, as_staff(conn, "cb_case_worker"), **BASE, description="  March rent  ")
    assert r.request.description == "March rent"


def test_whoami(conn):
    w = whoami(as_staff(conn, "hr_finance"))
    assert (w.staff_id, w.role, w.nonprofit_id, w.nonprofit_name) == (
        "hr_finance", "finance", "np_hr", "Harbor Relief Network"
    )


def test_list_participants_scoped_and_searchable(conn):  # FR-1, SEC-3
    fin = as_staff(conn, "cb_finance")
    assert {p.id for p in list_participants(conn, fin).participants} == {"par_cb_ana", "par_cb_ben", "par_cb_chloe"}
    assert [p.id for p in list_participants(conn, fin, query="tor").participants] == ["par_cb_ana"]
    assert [p.id for p in list_participants(conn, fin, query="ANA").participants] == ["par_cb_ana"]
    assert len(list_participants(conn, fin, limit=1).participants) == 1


@pytest.mark.parametrize("q", ["%", "_"])
def test_participant_search_treats_wildcards_literally(conn, q):  # Review Focus 2
    assert list_participants(conn, as_staff(conn, "cb_manager"), query=q).participants == []


@pytest.mark.parametrize("kw", [{"limit": 0}, {"limit": 201}, {"query": "x" * 101}])
def test_list_participants_validation(conn, kw):
    expect_error(ErrorCode.VALIDATION_ERROR, list_participants, conn, as_staff(conn, "cb_manager"), **kw)


def test_list_funds_scoped(conn):  # FR-1, SEC-3
    out = list_funds(conn, as_staff(conn, "hr_manager"))
    assert {f.id for f in out.funds} == {"fund_hr_general", "fund_hr_utility"}
    general = next(f for f in out.funds if f.id == "fund_hr_general")
    assert general.allocation.display == "5000.00"


def test_new_request_helper_works(conn):
    assert new_request(conn).startswith("req_")
