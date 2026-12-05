"""MCP tool layer, exercised in-process through the SDK client (no subprocess)."""

import pytest
from mcp import Client

from community_bridge.cli import main
from community_bridge.server import build_server

TOOLS = {
    "whoami", "list_participants", "list_funds", "create_request", "approve_request",
    "reject_request", "record_payment", "get_request", "list_requests", "get_funding_summary",
}
CREATE = {"participant_id": "par_cb_ana", "fund_id": "fund_cb_esg", "purpose_category": "rent", "amount": "300.00"}


async def call(db_file, staff_id, tool, args=None):
    async with Client(build_server(db_file, staff_id)) as client:
        return await client.call_tool(tool, args or {})


def error_code(result):
    assert result.is_error, result
    return result.structured_content["error"]["code"]


@pytest.mark.anyio
async def test_lists_ten_tools_with_schemas(db_file):  # NFR-5, G1
    async with Client(build_server(db_file, "cb_case_worker")) as client:
        tools = (await client.list_tools()).tools
    assert {t.name for t in tools} == TOOLS
    for t in tools:
        assert t.description and t.input_schema and t.output_schema, t.name
        assert not {"staff_id", "role", "nonprofit_id"} & set(t.input_schema.get("properties", {})), t.name
    create = next(t for t in tools if t.name == "create_request")
    assert create.input_schema["properties"]["amount"]["type"] == "string"
    assert set(create.input_schema["required"]) == {"participant_id", "fund_id", "purpose_category", "amount"}


@pytest.mark.anyio
async def test_success_result_is_structured(db_file):  # NFR-5
    res = await call(db_file, "cb_case_worker", "create_request", CREATE)
    assert not res.is_error
    assert res.structured_content["request"]["status"] == "Pending"
    assert res.structured_content["request"]["amount"] == {"cents": 30000, "display": "300.00"}
    assert '"Pending"' in res.content[0].text


@pytest.mark.anyio
async def test_error_result_shape(db_file):  # §7 errors
    res = await call(db_file, "cb_case_worker", "approve_request", {"request_id": "req_x"})
    assert error_code(res) == "FORBIDDEN"
    assert '"FORBIDDEN"' in res.content[0].text


@pytest.mark.anyio
@pytest.mark.parametrize("staff_id", [None, "ghost"])
async def test_unknown_identity_every_tool(db_file, staff_id):  # AC-13, SEC-1
    assert error_code(await call(db_file, staff_id, "whoami")) == "UNAUTHENTICATED"
    assert error_code(await call(db_file, staff_id, "list_funds")) == "UNAUTHENTICATED"
    assert error_code(await call(db_file, staff_id, "create_request", CREATE)) == "UNAUTHENTICATED"


@pytest.mark.anyio
async def test_extra_scope_arguments_are_ignored(db_file):  # AC-15, SEC-3
    res = await call(db_file, "cb_case_worker", "create_request",
                     {**CREATE, "nonprofit_id": "np_hr", "role": "finance", "staff_id": "hr_manager"})
    assert not res.is_error
    rid = res.structured_content["request"]["id"]
    assert not (await call(db_file, "cb_manager", "get_request", {"request_id": rid})).is_error
    assert error_code(await call(db_file, "hr_manager", "get_request", {"request_id": rid})) == "NOT_FOUND"
    pay = await call(db_file, "cb_case_worker", "record_payment", {"request_id": rid, "role": "finance"})
    assert error_code(pay) == "FORBIDDEN"


@pytest.mark.anyio
async def test_validation_error_code_from_service(db_file):  # AC-14
    res = await call(db_file, "cb_case_worker", "create_request", {**CREATE, "amount": "1.234"})
    assert error_code(res) == "VALIDATION_ERROR"


@pytest.mark.anyio
async def test_schema_rejects_number_amount(db_file):  # AC-14 (SDK schema validation)
    res = await call(db_file, "cb_case_worker", "create_request", {**CREATE, "amount": 300.5})
    assert res.is_error


@pytest.mark.anyio
async def test_unexpected_error_is_internal_without_details(db_file, monkeypatch):
    from community_bridge import services

    def boom(*a, **k):
        raise RuntimeError("secret internals")

    monkeypatch.setattr(services, "list_funds", boom)
    res = await call(db_file, "cb_finance", "list_funds")
    assert error_code(res) == "INTERNAL_ERROR"
    assert "secret internals" not in res.content[0].text


def test_serve_refuses_missing_db(tmp_path, monkeypatch, capsys):  # Review Focus 4
    db = tmp_path / "missing.db"
    monkeypatch.setenv("COMMUNITY_BRIDGE_DB", str(db))
    assert main(["serve"]) == 2
    assert "community-bridge reset" in capsys.readouterr().err
    assert not db.exists()


@pytest.mark.parametrize("staff_id,warned", [("bogus_typo", True), ("cb_manager", False)])
def test_serve_warns_on_unknown_identity(db_file, staff_id, warned):  # spec §8
    import os
    import subprocess
    import sys

    env = {**os.environ, "COMMUNITY_BRIDGE_DB": str(db_file), "COMMUNITY_BRIDGE_STAFF_ID": staff_id}
    proc = subprocess.run([sys.executable, "-m", "community_bridge", "serve"], stdin=subprocess.DEVNULL, check=False,
                          capture_output=True, text=True, env=env, timeout=30)
    assert proc.stdout == ""
    assert ("not a known staff member" in proc.stderr) is warned
    assert staff_id not in proc.stderr or not warned
