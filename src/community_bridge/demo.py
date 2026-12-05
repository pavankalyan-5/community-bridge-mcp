"""Reproducible MCP client demonstration over stdio (no language model involved).

Each fixture identity runs as its own server subprocess against the same database, which mirrors the
real trust model: identity is set by whoever launches the server, never by a tool argument.
"""

import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, TextIO

from mcp import Client, StdioServerParameters
from mcp.client.stdio import get_default_environment


@asynccontextmanager
async def open_session(staff_id: str, db_path: Path) -> AsyncIterator[Client]:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "community_bridge", "serve"],
        env=get_default_environment() | {"COMMUNITY_BRIDGE_STAFF_ID": staff_id, "COMMUNITY_BRIDGE_DB": str(db_path)},
    )
    async with Client(params) as client:
        yield client


async def call(client: Client, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await client.call_tool(tool, args)
    if result.is_error:
        raise RuntimeError(f"{tool} failed: {result.content[0].text}")
    return result.structured_content


async def run_demo(db_path: Path, out: TextIO = sys.stdout) -> dict[str, Any]:
    def say(line: str) -> None:
        print(line, file=out, flush=True)

    async with open_session("cb_case_worker", db_path) as s:
        tools = (await s.list_tools()).tools
        say(f"[cb_case_worker] discovered {len(tools)} tools: {', '.join(sorted(t.name for t in tools))}")
        created = await call(s, "create_request", {
            "participant_id": "par_cb_ana", "fund_id": "fund_cb_esg", "purpose_category": "rent",
            "amount": "300.00", "description": "December rent", "client_request_id": "demo-001",
        })
        req = created["request"]
        say(f"[cb_case_worker] create_request  -> {req['id']} {req['status']}  ${req['amount']['display']}")

    async with open_session("cb_manager", db_path) as s:
        approved = await call(s, "approve_request", {"request_id": req["id"]})
        say(f"[cb_manager]     approve_request -> {approved['request']['status']}  "
            f"available ${approved['fund_summary']['available']['display']}")

    async with open_session("cb_finance", db_path) as s:
        paid = await call(s, "record_payment", {"request_id": req["id"]})
        say(f"[cb_finance]     record_payment  -> {paid['request']['status']}      "
            f"paid ${paid['fund_summary']['paid']['display']}")
        summary = await call(s, "get_funding_summary", {"fund_id": "fund_cb_esg"})

    final = summary["funds"][0]
    say(f"Final fund_cb_esg: allocation {final['allocation']['display']} | committed {final['committed']['display']}"
        f" | paid {final['paid']['display']} | available {final['available']['display']}")
    return final
