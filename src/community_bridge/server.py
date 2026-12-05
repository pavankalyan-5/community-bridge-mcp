"""MCP tool layer. Handlers are thin: resolve identity, call one service function, map the result.

Identity comes only from the server's configuration (staff_id passed in by the CLI from the environment).
No tool accepts staff_id, role or nonprofit_id (SEC-1, SEC-3).
"""

import json
import logging
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, Field

from . import services
from .db import connect
from .errors import AppError, ErrorCode
from .identity import Caller, resolve_caller
from .models import (
    FundingChangeResult,
    FundingSummaryOut,
    FundsOut,
    GetRequestOut,
    ParticipantsOut,
    RequestResult,
    RequestsOut,
    WhoAmIOut,
)

log = logging.getLogger(__name__)

PurposeArg = Literal["rent", "utilities", "transportation", "other"]
StatusArg = Literal["Pending", "Approved", "Rejected", "Paid"]
LimitArg = Annotated[int, Field(ge=1, le=200, description="Maximum rows to return (1-200).")]
OffsetArg = Annotated[int, Field(ge=0, description="Rows to skip, for paging.")]
AmountArg = Annotated[str, Field(description='USD amount as a string with up to 2 decimals, e.g. "300.00".')]
NoteArg = Annotated[str | None, Field(description="Optional note, up to 500 characters.")]

READ_ONLY = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def _text_result(payload: dict, is_error: bool = False) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload, indent=2))],
        structured_content=payload,
        is_error=is_error,
    )


def _invoke(db_path: Path, staff_id: str | None, fn: Callable[[sqlite3.Connection, Caller], BaseModel]) -> CallToolResult:
    try:
        with closing(connect(db_path)) as conn:
            caller = resolve_caller(conn, staff_id)
            result = fn(conn, caller)
        return _text_result(result.model_dump(mode="json"))
    except AppError as err:
        log.info("tool error %s: %s", err.code, err.message)
        return _text_result(err.to_payload(), is_error=True)
    except Exception:
        log.exception("unexpected tool failure")
        return _text_result(AppError(ErrorCode.INTERNAL_ERROR, "Internal error.").to_payload(), is_error=True)


def build_server(db_path: Path, staff_id: str | None) -> MCPServer:
    mcp = MCPServer(
        "community-bridge",
        instructions=(
            "Emergency-assistance requests for a nonprofit. Your identity, role and nonprofit are fixed by the "
            "server configuration. Money amounts are USD strings like \"300.00\"."
        ),
    )

    def run(fn: Callable[[sqlite3.Connection, Caller], BaseModel]) -> CallToolResult:
        return _invoke(db_path, staff_id, fn)

    @mcp.tool(description="Show the configured staff member: role and nonprofit. Any role. No side effects.",
              annotations=READ_ONLY)
    def whoami() -> Annotated[CallToolResult, WhoAmIOut]:
        return run(lambda conn, caller: services.whoami(caller))

    @mcp.tool(description="List or search participants of your nonprofit by first or last name. Any role. "
                          "No side effects.", annotations=READ_ONLY)
    def list_participants(
        query: Annotated[str | None, Field(description="Case-insensitive name substring.")] = None,
        limit: LimitArg = 50,
    ) -> Annotated[CallToolResult, ParticipantsOut]:
        return run(lambda conn, caller: services.list_participants(conn, caller, query=query, limit=limit))

    @mcp.tool(description="List your nonprofit's funds with their allocations. Any role. No side effects.",
              annotations=READ_ONLY)
    def list_funds() -> Annotated[CallToolResult, FundsOut]:
        return run(lambda conn, caller: services.list_funds(conn, caller))

    @mcp.tool(
        description="Submit an assistance request (case workers only). Creates a Pending request; does not reserve "
                    "money. Safe to retry when the same client_request_id is sent.",
        annotations=WRITE,
    )
    def create_request(
        participant_id: str,
        fund_id: str,
        purpose_category: PurposeArg,
        amount: AmountArg,
        description: Annotated[str | None, Field(description="Optional details, up to 500 characters.")] = None,
        client_request_id: Annotated[
            str | None, Field(description="Optional retry key (1-64 of A-Z a-z 0-9 _ -). Replays return the "
                                          "original request.")
        ] = None,
    ) -> Annotated[CallToolResult, RequestResult]:
        return run(lambda conn, caller: services.create_request(
            conn, caller, participant_id=participant_id, fund_id=fund_id, purpose_category=purpose_category,
            amount=amount, description=description, client_request_id=client_request_id,
        ))

    @mcp.tool(
        description="Approve a Pending request (program managers only). Reserves the full amount against its fund; "
                    "fails if funds are insufficient. Safe to retry.",
        annotations=WRITE,
    )
    def approve_request(request_id: str, note: NoteArg = None) -> Annotated[CallToolResult, FundingChangeResult]:
        return run(lambda conn, caller: services.approve_request(conn, caller, request_id=request_id, note=note))

    @mcp.tool(
        description="Reject a Pending request (program managers only). Funding is unchanged. Safe to retry.",
        annotations=WRITE,
    )
    def reject_request(request_id: str, note: NoteArg = None) -> Annotated[CallToolResult, RequestResult]:
        return run(lambda conn, caller: services.reject_request(conn, caller, request_id=request_id, note=note))

    @mcp.tool(
        description="Record a simulated payment for an Approved request (finance staff only), for the full approved "
                    "amount. Moves money from committed to paid. Safe to retry; pays at most once.",
        annotations=WRITE,
    )
    def record_payment(request_id: str) -> Annotated[CallToolResult, FundingChangeResult]:
        return run(lambda conn, caller: services.record_payment(conn, caller, request_id=request_id))

    @mcp.tool(description="Get one request of your nonprofit by id. Any role. No side effects.", annotations=READ_ONLY)
    def get_request(request_id: str) -> Annotated[CallToolResult, GetRequestOut]:
        return run(lambda conn, caller: services.get_request(conn, caller, request_id=request_id))

    @mcp.tool(description="List your nonprofit's requests, newest first, optionally filtered by status, fund or "
                          "participant. Any role. No side effects.", annotations=READ_ONLY)
    def list_requests(
        status: StatusArg | None = None,
        fund_id: str | None = None,
        participant_id: str | None = None,
        limit: LimitArg = 50,
        offset: OffsetArg = 0,
    ) -> Annotated[CallToolResult, RequestsOut]:
        return run(lambda conn, caller: services.list_requests(
            conn, caller, status=status, fund_id=fund_id, participant_id=participant_id, limit=limit, offset=offset,
        ))

    @mcp.tool(description="Funding summary per fund: allocation, committed, paid, available (plus informational "
                          "pending_requested), with totals. Any role. No side effects.", annotations=READ_ONLY)
    def get_funding_summary(fund_id: str | None = None) -> Annotated[CallToolResult, FundingSummaryOut]:
        return run(lambda conn, caller: services.get_funding_summary(conn, caller, fund_id=fund_id))

    return mcp
