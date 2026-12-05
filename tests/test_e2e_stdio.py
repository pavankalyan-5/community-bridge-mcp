"""End-to-end over real stdio: each staff identity is a separate server subprocess on one shared DB (AC-17)."""

import io

import pytest

from community_bridge.demo import open_session, run_demo


@pytest.mark.anyio
async def test_demo_flow_end_to_end(db_file):  # AC-17, NFR-6
    out = io.StringIO()
    final = await run_demo(db_file, out)
    assert (final["paid"]["display"], final["committed"]["display"], final["available"]["display"]) == (
        "300.00", "0.00", "9700.00"
    )
    text = out.getvalue()
    assert "discovered 10 tools" in text
    assert "Final fund_cb_esg: allocation 10000.00 | committed 0.00 | paid 300.00 | available 9700.00" in text


@pytest.mark.anyio
async def test_demo_rerun_is_idempotent(db_file):  # BR-6 via MCP: replayed create, repeat approve/pay
    await run_demo(db_file, io.StringIO())
    final = await run_demo(db_file, io.StringIO())
    assert (final["paid"]["display"], final["available"]["display"]) == ("300.00", "9700.00")


@pytest.mark.anyio
async def test_forbidden_over_stdio(db_file):  # SEC-2 via MCP
    async with open_session("cb_case_worker", db_file) as s:
        res = await s.call_tool("approve_request", {"request_id": "req_x"})
    assert res.is_error and res.structured_content["error"]["code"] == "FORBIDDEN"


@pytest.mark.anyio
async def test_unauthenticated_over_stdio(db_file):  # AC-13 via MCP
    async with open_session("ghost", db_file) as s:
        res = await s.call_tool("whoami", {})
    assert res.is_error and res.structured_content["error"]["code"] == "UNAUTHENTICATED"


@pytest.mark.anyio
async def test_schema_error_over_stdio(db_file):  # AC-14 (number amount)
    async with open_session("cb_case_worker", db_file) as s:
        res = await s.call_tool(
            "create_request",
            {"participant_id": "par_cb_ana", "fund_id": "fund_cb_esg", "purpose_category": "rent", "amount": 300.5},
        )
    assert res.is_error
