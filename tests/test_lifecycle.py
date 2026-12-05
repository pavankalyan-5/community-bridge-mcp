import pytest
from helpers import as_staff, expect_error, new_request, snapshot

from community_bridge.errors import ErrorCode
from community_bridge.services import (
    approve_request,
    get_funding_summary,
    record_payment,
    reject_request,
)


def bal(conn, fund="fund_cb_esg"):
    s = get_funding_summary(conn, as_staff(conn, "cb_finance"), fund_id=fund).funds[0]
    return s.committed.display, s.paid.display, s.available.display


def approve(conn, rid, staff="cb_manager"):
    return approve_request(conn, as_staff(conn, staff), request_id=rid)


def reject(conn, rid, staff="cb_manager"):
    return reject_request(conn, as_staff(conn, staff), request_id=rid)


def pay(conn, rid, staff="cb_finance"):
    return record_payment(conn, as_staff(conn, staff), request_id=rid)


def audit_count(conn):
    return conn.execute("SELECT count(*) FROM audit_events").fetchone()[0]


def test_happy_path_matches_brief(conn):  # AC-1..3, BR-2, FR-3, FR-5
    rid = new_request(conn)
    assert bal(conn) == ("0.00", "0.00", "10000.00")
    a = approve(conn, rid)
    assert a.request.status == "Approved" and a.request.decided_by == "cb_manager"
    assert a.already_applied is False
    assert bal(conn) == ("300.00", "0.00", "9700.00")
    assert a.fund_summary.available.display == "9700.00"
    p = pay(conn, rid)
    assert p.request.status == "Paid" and p.request.payment.recorded_by == "cb_finance"
    assert p.request.payment.id.startswith("pay_")
    assert bal(conn) == ("0.00", "300.00", "9700.00")
    assert (p.fund_summary.paid.display, p.fund_summary.committed.display) == ("300.00", "0.00")
    assert audit_count(conn) == 3


def test_reject_leaves_funding_unchanged(conn):  # FR-4
    rid = new_request(conn)
    r = reject_request(conn, as_staff(conn, "cb_manager"), request_id=rid, note="Duplicate")
    assert r.request.status == "Rejected" and r.request.decision_note == "Duplicate"
    assert r.request.decided_by == "cb_manager"
    assert bal(conn) == ("0.00", "0.00", "10000.00")


def test_approve_note_recorded(conn):
    rid = new_request(conn)
    a = approve_request(conn, as_staff(conn, "cb_manager"), request_id=rid, note="  Verified lease  ")
    assert a.request.decision_note == "Verified lease"


def test_insufficient_funds(conn):  # AC-4, BR-3, BR-8
    rid = new_request(conn, amount="600.00", fund_id="fund_cb_small")
    before = snapshot(conn)
    err = expect_error(ErrorCode.INSUFFICIENT_FUNDS, approve, conn, rid)
    assert err.details["available"] == "500.00" and err.details["requested"] == "600.00"
    assert snapshot(conn) == before
    assert bal(conn, "fund_cb_small") == ("0.00", "0.00", "500.00")


def test_exact_remaining_balance_can_be_approved(conn):  # BR-3 boundary
    approve(conn, new_request(conn, amount="500.00", fund_id="fund_cb_small"))
    assert bal(conn, "fund_cb_small") == ("500.00", "0.00", "0.00")
    expect_error(ErrorCode.INSUFFICIENT_FUNDS, approve, conn, new_request(conn, amount="0.01", fund_id="fund_cb_small"))


def test_paid_money_stays_spent(conn):  # BR-2: payment does not free up funds
    rid = new_request(conn, amount="400.00", fund_id="fund_cb_small")
    approve(conn, rid)
    pay(conn, rid)
    expect_error(ErrorCode.INSUFFICIENT_FUNDS, approve, conn, new_request(conn, amount="100.01", fund_id="fund_cb_small"))
    approve(conn, new_request(conn, amount="100.00", fund_id="fund_cb_small"))
    assert bal(conn, "fund_cb_small") == ("100.00", "400.00", "0.00")


def test_repeat_approve_is_already_applied(conn):  # AC-6, BR-5
    rid = new_request(conn)
    approve(conn, rid, "cb_manager")
    audits = audit_count(conn)
    again = approve(conn, rid, "cb_manager_2")
    assert again.already_applied is True
    assert again.request.decided_by == "cb_manager"
    assert bal(conn) == ("300.00", "0.00", "9700.00")
    assert audit_count(conn) == audits


def test_approve_after_paid_is_already_applied(conn):  # Review Focus 5
    rid = new_request(conn)
    approve(conn, rid)
    pay(conn, rid)
    again = approve(conn, rid)
    assert again.already_applied is True and again.request.status == "Paid"
    assert bal(conn) == ("0.00", "300.00", "9700.00")


def test_repeat_payment_is_already_applied(conn):  # AC-7, BR-5
    rid = new_request(conn)
    approve(conn, rid)
    pay(conn, rid)
    again = pay(conn, rid)
    assert again.already_applied is True and again.request.payment.recorded_by == "cb_finance"
    assert conn.execute("SELECT count(*) FROM payments").fetchone()[0] == 1
    assert bal(conn) == ("0.00", "300.00", "9700.00")


def test_repeat_reject_is_already_applied(conn):  # §5.3
    rid = new_request(conn)
    reject(conn, rid)
    before = snapshot(conn)
    again = reject(conn, rid, "cb_manager_2")
    assert again.already_applied is True and again.request.decided_by == "cb_manager"
    assert snapshot(conn) == before


def _bring_to(conn, state):
    rid = new_request(conn)
    if state in ("approved", "paid"):
        approve(conn, rid)
    if state == "paid":
        pay(conn, rid)
    if state == "rejected":
        reject(conn, rid)
    return rid


@pytest.mark.parametrize(
    "state,action",
    [("approved", reject), ("rejected", approve), ("pending", pay), ("rejected", pay), ("paid", reject)],
)
def test_invalid_transitions(conn, state, action):  # AC-8, BR-1, BR-8
    rid = _bring_to(conn, state)
    before = snapshot(conn)
    expect_error(ErrorCode.INVALID_TRANSITION, action, conn, rid)
    assert snapshot(conn) == before


@pytest.mark.parametrize(
    "staff,action,state",
    [
        ("cb_finance", approve, "pending"),
        ("cb_case_worker", approve, "pending"),
        ("cb_case_worker", reject, "pending"),
        ("cb_case_worker", pay, "approved"),
        ("cb_manager", pay, "approved"),
    ],
)
def test_role_restrictions(conn, staff, action, state):  # AC-11, SEC-2
    rid = _bring_to(conn, state)
    before = snapshot(conn)
    expect_error(ErrorCode.FORBIDDEN, action, conn, rid, staff)
    assert snapshot(conn) == before


def test_forbidden_checked_before_lookup(conn):  # §5.6: no existence leak to wrong role
    expect_error(ErrorCode.FORBIDDEN, approve, conn, "req_does_not_exist", "cb_finance")


def test_foreign_nonprofit_cannot_act(conn):  # AC-12, SEC-3
    rid = new_request(conn)
    before = snapshot(conn)
    expect_error(ErrorCode.NOT_FOUND, approve, conn, rid, "hr_manager")
    expect_error(ErrorCode.NOT_FOUND, reject, conn, rid, "hr_manager")
    assert snapshot(conn) == before
    approve(conn, rid)
    expect_error(ErrorCode.NOT_FOUND, pay, conn, rid, "hr_finance")
    assert bal(conn) == ("300.00", "0.00", "9700.00")


def test_unknown_request_not_found(conn):
    expect_error(ErrorCode.NOT_FOUND, approve, conn, "req_nope")
    expect_error(ErrorCode.NOT_FOUND, pay, conn, "")


def test_note_too_long(conn):
    rid = new_request(conn)
    expect_error(ErrorCode.VALIDATION_ERROR, reject_request, conn, as_staff(conn, "cb_manager"),
                 request_id=rid, note="x" * 501)


def test_summary_totals_and_pending(conn):  # FR-7
    new_request(conn, amount="100.00")
    approve(conn, new_request(conn, amount="50.00", fund_id="fund_cb_small"))
    out = get_funding_summary(conn, as_staff(conn, "cb_case_worker"))
    by_id = {f.fund_id: f for f in out.funds}
    assert set(by_id) == {"fund_cb_esg", "fund_cb_small"}
    assert by_id["fund_cb_esg"].pending_requested.display == "100.00"
    assert by_id["fund_cb_esg"].available.display == "10000.00"
    assert out.totals.allocation.display == "10500.00"
    assert out.totals.committed.display == "50.00"
    assert out.totals.available.display == "10450.00"
    assert out.totals.pending_requested.display == "100.00"


def test_summary_unknown_or_foreign_fund(conn):
    expect_error(ErrorCode.NOT_FOUND, get_funding_summary, conn, as_staff(conn, "cb_finance"), fund_id="fund_hr_general")
