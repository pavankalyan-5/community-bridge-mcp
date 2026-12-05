"""Caller identity and role permissions (SEC-1, SEC-2). Identity never comes from tool arguments."""

import sqlite3
from dataclasses import dataclass
from enum import StrEnum

from .errors import AppError, ErrorCode


class Role(StrEnum):
    CASE_WORKER = "case_worker"
    PROGRAM_MANAGER = "program_manager"
    FINANCE = "finance"


class Action(StrEnum):
    READ = "read"
    CREATE_REQUEST = "create_request"
    DECIDE_REQUEST = "decide_request"
    RECORD_PAYMENT = "record_payment"


PERMISSIONS: dict[Action, frozenset[Role]] = {
    Action.READ: frozenset(Role),
    Action.CREATE_REQUEST: frozenset({Role.CASE_WORKER}),
    Action.DECIDE_REQUEST: frozenset({Role.PROGRAM_MANAGER}),
    Action.RECORD_PAYMENT: frozenset({Role.FINANCE}),
}


@dataclass(frozen=True)
class Caller:
    staff_id: str
    display_name: str
    role: Role
    nonprofit_id: str
    nonprofit_name: str


def resolve_caller(conn: sqlite3.Connection, staff_id: str | None) -> Caller:
    """Resolve the trusted, server-configured staff ID to its role and nonprofit."""
    if not staff_id:
        raise AppError(
            ErrorCode.UNAUTHENTICATED,
            "No staff identity configured for this server (set COMMUNITY_BRIDGE_STAFF_ID).",
        )
    row = conn.execute(
        "SELECT s.id, s.display_name, s.role, s.nonprofit_id, n.name AS nonprofit_name"
        " FROM staff s JOIN nonprofits n ON n.id = s.nonprofit_id WHERE s.id = ?",
        (staff_id,),
    ).fetchone()
    if row is None:
        raise AppError(ErrorCode.UNAUTHENTICATED, "The configured staff identity is not recognized.")
    return Caller(row["id"], row["display_name"], Role(row["role"]), row["nonprofit_id"], row["nonprofit_name"])


def authorize(caller: Caller, action: Action) -> None:
    if caller.role not in PERMISSIONS[action]:
        raise AppError(
            ErrorCode.FORBIDDEN,
            f"Role '{caller.role}' is not permitted to {action.value.replace('_', ' ')}.",
            {"action": action.value, "role": caller.role.value},
        )
