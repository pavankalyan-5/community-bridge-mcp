import pytest
from helpers import as_staff, expect_error, new_request

from community_bridge.errors import ErrorCode
from community_bridge.services import (
    approve_request,
    get_funding_summary,
    get_request,
    list_funds,
    list_participants,
    list_requests,
)


def test_get_request_any_cb_role(conn):  # FR-6
    rid = new_request(conn)
    for s in ("cb_case_worker", "cb_manager", "cb_finance"):
        assert get_request(conn, as_staff(conn, s), request_id=rid).request.id == rid


def test_list_requests_filters_and_total(conn):  # FR-6
    a = new_request(conn)
    new_request(conn, amount="20.00")
    new_request(conn, amount="10.00", fund_id="fund_cb_small", participant_id="par_cb_ben")
    approve_request(conn, as_staff(conn, "cb_manager"), request_id=a)
    fin = as_staff(conn, "cb_finance")
    assert [r.id for r in list_requests(conn, fin, status="Approved").requests] == [a]
    assert list_requests(conn, fin, fund_id="fund_cb_esg").total == 2
    assert list_requests(conn, fin, participant_id="par_cb_ben").total == 1
    page = list_requests(conn, fin, limit=1)
    assert len(page.requests) == 1 and page.total == 3
    assert len(list_requests(conn, fin, limit=2, offset=2).requests) == 1


def test_list_requests_newest_first(conn):
    first = new_request(conn)
    second = new_request(conn)
    ids = [r.id for r in list_requests(conn, as_staff(conn, "cb_manager")).requests]
    assert ids.index(second) < ids.index(first)


@pytest.mark.parametrize("hr", ["hr_case_worker", "hr_manager", "hr_finance"])
def test_hr_cannot_see_cb(conn, hr):  # AC-12, SEC-3
    rid = new_request(conn)
    caller = as_staff(conn, hr)
    expect_error(ErrorCode.NOT_FOUND, get_request, conn, caller, request_id=rid)
    assert list_requests(conn, caller).total == 0
    assert list_requests(conn, caller, fund_id="fund_cb_esg").total == 0
    assert all(f.fund_id.startswith("fund_hr") for f in get_funding_summary(conn, caller).funds)
    assert all(f.id.startswith("fund_hr") for f in list_funds(conn, caller).funds)
    assert all(p.id.startswith("par_hr") for p in list_participants(conn, caller).participants)


def test_hr_summary_unaffected_by_cb_activity(conn):  # SEC-3
    approve_request(conn, as_staff(conn, "cb_manager"), request_id=new_request(conn))
    totals = get_funding_summary(conn, as_staff(conn, "hr_finance")).totals
    assert (totals.committed.display, totals.available.display) == ("0.00", "7000.00")


@pytest.mark.parametrize("kw", [{"status": "Done"}, {"limit": 0}, {"limit": 201}, {"offset": -1}])
def test_list_requests_validation(conn, kw):
    expect_error(ErrorCode.VALIDATION_ERROR, list_requests, conn, as_staff(conn, "cb_manager"), **kw)
