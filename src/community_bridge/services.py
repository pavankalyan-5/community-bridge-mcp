"""Business rules: one function per MCP tool. Check order per spec §5.6:
identity (done by caller) -> input validation -> role -> scoped lookup -> state/idempotency -> funds -> write.
"""

import logging
import re
import sqlite3
import uuid

from . import repository
from .config import utc_now
from .db import write_txn
from .errors import AppError, ErrorCode
from .identity import Action, Caller, authorize
from .models import (
    FundingChangeResult,
    FundingSummaryOut,
    FundOut,
    FundsOut,
    FundSummary,
    GetRequestOut,
    Money,
    ParticipantOut,
    ParticipantsOut,
    PaymentInfo,
    Purpose,
    RequestOut,
    RequestResult,
    RequestsOut,
    Status,
    Totals,
    WhoAmIOut,
)
from .money import format_cents, parse_amount

log = logging.getLogger(__name__)

MAX_TEXT = 500
MAX_QUERY = 100
MAX_LIMIT = 200
_CLIENT_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


# ---------- validation helpers ----------

def _invalid(message: str, field: str) -> AppError:
    return AppError(ErrorCode.VALIDATION_ERROR, message, {"field": field})


def _clean_text(value: str | None, field: str, max_len: int = MAX_TEXT) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _invalid(f"{field} must be a string.", field)
    value = value.strip()
    if len(value) > max_len:
        raise _invalid(f"{field} must be at most {max_len} characters.", field)
    return value or None


def _check_limit(limit: int) -> None:
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_LIMIT:
        raise _invalid(f"limit must be between 1 and {MAX_LIMIT}.", "limit")


def _parse_purpose(value: str) -> Purpose:
    try:
        return Purpose(value)
    except ValueError:
        raise _invalid(f"purpose_category must be one of: {', '.join(p.value for p in Purpose)}.",
                       "purpose_category") from None


def _not_found(kind: str, ident: str) -> AppError:
    # Same answer whether the record is missing or belongs to another nonprofit (A6).
    return AppError(ErrorCode.NOT_FOUND, f"{kind} not found.", {f"{kind.lower()}_id": ident})


# ---------- mappers ----------

def request_out(row: sqlite3.Row) -> RequestOut:
    payment = None
    if row["payment_id"] is not None:
        payment = PaymentInfo(id=row["payment_id"], recorded_by=row["recorded_by"], recorded_at=row["recorded_at"])
    return RequestOut(
        id=row["id"],
        participant_id=row["participant_id"],
        fund_id=row["fund_id"],
        purpose_category=row["purpose_category"],
        description=row["description"],
        amount=Money.of(row["amount_cents"]),
        status=row["status"],
        client_request_id=row["client_request_id"],
        created_by=row["created_by"],
        created_at=row["created_at"],
        decided_by=row["decided_by"],
        decided_at=row["decided_at"],
        decision_note=row["decision_note"],
        payment=payment,
    )


# ---------- read tools ----------

def whoami(caller: Caller) -> WhoAmIOut:
    return WhoAmIOut(
        staff_id=caller.staff_id,
        display_name=caller.display_name,
        role=caller.role.value,
        nonprofit_id=caller.nonprofit_id,
        nonprofit_name=caller.nonprofit_name,
    )


def list_participants(
    conn: sqlite3.Connection, caller: Caller, *, query: str | None = None, limit: int = 50
) -> ParticipantsOut:
    query = _clean_text(query, "query", MAX_QUERY)
    _check_limit(limit)
    authorize(caller, Action.READ)
    rows = repository.search_participants(conn, caller.nonprofit_id, query, limit)
    return ParticipantsOut(
        participants=[
            ParticipantOut(id=r["id"], first_name=r["first_name"], last_name=r["last_name"], city=r["city"])
            for r in rows
        ]
    )


def list_funds(conn: sqlite3.Connection, caller: Caller) -> FundsOut:
    authorize(caller, Action.READ)
    rows = repository.list_funds(conn, caller.nonprofit_id)
    return FundsOut(funds=[FundOut(id=r["id"], name=r["name"], allocation=Money.of(r["allocation_cents"]))
                           for r in rows])


def get_request(conn: sqlite3.Connection, caller: Caller, *, request_id: str) -> GetRequestOut:
    authorize(caller, Action.READ)
    row = repository.get_request(conn, caller.nonprofit_id, request_id)
    if row is None:
        raise _not_found("Request", request_id)
    return GetRequestOut(request=request_out(row))


def list_requests(
    conn: sqlite3.Connection,
    caller: Caller,
    *,
    status: str | None = None,
    fund_id: str | None = None,
    participant_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> RequestsOut:
    if status is not None:
        try:
            status = Status(status).value
        except ValueError:
            raise _invalid(f"status must be one of: {', '.join(s.value for s in Status)}.", "status") from None
    _check_limit(limit)
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise _invalid("offset must be 0 or greater.", "offset")
    authorize(caller, Action.READ)
    rows, total = repository.list_requests(
        conn, caller.nonprofit_id, status=status, fund_id=fund_id, participant_id=participant_id,
        limit=limit, offset=offset,
    )
    return RequestsOut(requests=[request_out(r) for r in rows], total=total)


# ---------- create ----------

def create_request(
    conn: sqlite3.Connection,
    caller: Caller,
    *,
    participant_id: str,
    fund_id: str,
    purpose_category: str,
    amount: str,
    description: str | None = None,
    client_request_id: str | None = None,
) -> RequestResult:
    purpose = _parse_purpose(purpose_category)
    amount_cents = parse_amount(amount)
    description = _clean_text(description, "description")
    if client_request_id is not None and (
        not isinstance(client_request_id, str) or _CLIENT_ID_RE.fullmatch(client_request_id) is None
    ):
        raise _invalid("client_request_id must be 1-64 characters of letters, digits, '_' or '-'.",
                       "client_request_id")
    authorize(caller, Action.CREATE_REQUEST)

    with write_txn(conn):
        if client_request_id is not None:
            existing = repository.find_by_client_id(conn, caller.nonprofit_id, caller.staff_id, client_request_id)
            if existing is not None:
                same = (
                    existing["participant_id"] == participant_id
                    and existing["fund_id"] == fund_id
                    and existing["purpose_category"] == purpose.value
                    and existing["description"] == description
                    and existing["amount_cents"] == amount_cents
                )
                if not same:
                    raise AppError(
                        ErrorCode.IDEMPOTENCY_CONFLICT,
                        "client_request_id was already used for a different request.",
                        {"client_request_id": client_request_id, "request_id": existing["id"]},
                    )
                log.info("create_request replay %s by %s", existing["id"], caller.staff_id)
                return RequestResult(request=request_out(existing), already_applied=True)

        if repository.get_participant(conn, caller.nonprofit_id, participant_id) is None:
            raise _not_found("Participant", participant_id)
        if repository.get_fund(conn, caller.nonprofit_id, fund_id) is None:
            raise _not_found("Fund", fund_id)

        request_id = f"req_{uuid.uuid4().hex}"
        now = utc_now()
        repository.insert_request(conn, row={
            "id": request_id,
            "nonprofit_id": caller.nonprofit_id,
            "participant_id": participant_id,
            "fund_id": fund_id,
            "purpose_category": purpose.value,
            "description": description,
            "amount_cents": amount_cents,
            "status": "Pending",
            "client_request_id": client_request_id,
            "created_by": caller.staff_id,
            "created_at": now,
        })
        repository.insert_audit(
            conn, nonprofit_id=caller.nonprofit_id, staff_id=caller.staff_id, action="create",
            request_id=request_id, at=now, details={"amount_cents": amount_cents, "fund_id": fund_id},
        )
        row = repository.get_request(conn, caller.nonprofit_id, request_id)
    log.info("create_request %s by %s", request_id, caller.staff_id)
    return RequestResult(request=request_out(row), already_applied=False)


# ---------- funding ----------

def fund_summary(row: sqlite3.Row) -> FundSummary:
    available = row["allocation_cents"] - row["committed_cents"] - row["paid_cents"]
    return FundSummary(
        fund_id=row["fund_id"],
        name=row["name"],
        allocation=Money.of(row["allocation_cents"]),
        committed=Money.of(row["committed_cents"]),
        paid=Money.of(row["paid_cents"]),
        available=Money.of(available),
        pending_requested=Money.of(row["pending_cents"]),
    )


def get_funding_summary(conn: sqlite3.Connection, caller: Caller, *, fund_id: str | None = None) -> FundingSummaryOut:
    authorize(caller, Action.READ)
    rows = repository.fund_balances(conn, caller.nonprofit_id, fund_id)
    if fund_id is not None and not rows:
        raise _not_found("Fund", fund_id)
    funds = [fund_summary(r) for r in rows]

    def total(attr: str) -> Money:
        return Money.of(sum(getattr(f, attr).cents for f in funds))

    totals = Totals(
        allocation=total("allocation"), committed=total("committed"), paid=total("paid"),
        available=total("available"), pending_requested=total("pending_requested"),
    )
    return FundingSummaryOut(funds=funds, totals=totals)


def _summary_for(conn: sqlite3.Connection, nonprofit_id: str, fund_id: str) -> FundSummary:
    return fund_summary(repository.fund_balances(conn, nonprofit_id, fund_id)[0])


# ---------- state transitions (spec §5.3) ----------

# (action, current status) -> "apply" | "already" | "invalid"
TRANSITIONS: dict[tuple[str, str], str] = {
    ("approve", "Pending"): "apply",
    ("approve", "Approved"): "already",
    ("approve", "Rejected"): "invalid",
    ("approve", "Paid"): "already",
    ("reject", "Pending"): "apply",
    ("reject", "Approved"): "invalid",
    ("reject", "Rejected"): "already",
    ("reject", "Paid"): "invalid",
    ("pay", "Pending"): "invalid",
    ("pay", "Approved"): "apply",
    ("pay", "Rejected"): "invalid",
    ("pay", "Paid"): "already",
}


def _load_for_transition(conn: sqlite3.Connection, caller: Caller, request_id: str, action: str) -> tuple[sqlite3.Row, str]:
    row = repository.get_request(conn, caller.nonprofit_id, request_id)
    if row is None:
        raise _not_found("Request", request_id)
    outcome = TRANSITIONS[(action, row["status"])]
    if outcome == "invalid":
        raise AppError(
            ErrorCode.INVALID_TRANSITION,
            f"Cannot {action} a request that is {row['status']}.",
            {"request_id": request_id, "status": row["status"]},
        )
    return row, outcome


def _audit(conn: sqlite3.Connection, caller: Caller, action: str, request_id: str, at: str, **details) -> None:
    repository.insert_audit(conn, nonprofit_id=caller.nonprofit_id, staff_id=caller.staff_id, action=action,
                            request_id=request_id, at=at, details=details)


def approve_request(
    conn: sqlite3.Connection, caller: Caller, *, request_id: str, note: str | None = None
) -> FundingChangeResult:
    note = _clean_text(note, "note")
    authorize(caller, Action.DECIDE_REQUEST)
    with write_txn(conn):  # BEGIN IMMEDIATE: the funds check and the status change are one atomic unit (BR-4)
        row, outcome = _load_for_transition(conn, caller, request_id, "approve")
        if outcome == "apply":
            balance = fund_summary(repository.fund_balances(conn, caller.nonprofit_id, row["fund_id"])[0])
            if row["amount_cents"] > balance.available.cents:
                raise AppError(
                    ErrorCode.INSUFFICIENT_FUNDS,
                    "The fund does not have enough available money to approve this request.",
                    {"fund_id": row["fund_id"], "requested": format_cents(row["amount_cents"]),
                     "available": balance.available.display},
                )
            now = utc_now()
            repository.set_decision(conn, caller.nonprofit_id, request_id, new_status="Approved",
                                    staff_id=caller.staff_id, at=now, note=note)
            _audit(conn, caller, "approve", request_id, now, amount_cents=row["amount_cents"])
            row = repository.get_request(conn, caller.nonprofit_id, request_id)
        summary = _summary_for(conn, caller.nonprofit_id, row["fund_id"])
    log.info("approve_request %s by %s (%s)", request_id, caller.staff_id, outcome)
    return FundingChangeResult(request=request_out(row), already_applied=outcome == "already", fund_summary=summary)


def reject_request(
    conn: sqlite3.Connection, caller: Caller, *, request_id: str, note: str | None = None
) -> RequestResult:
    note = _clean_text(note, "note")
    authorize(caller, Action.DECIDE_REQUEST)
    with write_txn(conn):
        row, outcome = _load_for_transition(conn, caller, request_id, "reject")
        if outcome == "apply":
            now = utc_now()
            repository.set_decision(conn, caller.nonprofit_id, request_id, new_status="Rejected",
                                    staff_id=caller.staff_id, at=now, note=note)
            _audit(conn, caller, "reject", request_id, now)
            row = repository.get_request(conn, caller.nonprofit_id, request_id)
    log.info("reject_request %s by %s (%s)", request_id, caller.staff_id, outcome)
    return RequestResult(request=request_out(row), already_applied=outcome == "already")


def record_payment(conn: sqlite3.Connection, caller: Caller, *, request_id: str) -> FundingChangeResult:
    authorize(caller, Action.RECORD_PAYMENT)
    with write_txn(conn):
        row, outcome = _load_for_transition(conn, caller, request_id, "pay")
        if outcome == "apply":
            now = utc_now()
            repository.mark_paid(conn, caller.nonprofit_id, request_id)
            repository.insert_payment(conn, row={
                "id": f"pay_{uuid.uuid4().hex}",
                "nonprofit_id": caller.nonprofit_id,
                "request_id": request_id,
                "amount_cents": row["amount_cents"],
                "recorded_by": caller.staff_id,
                "recorded_at": now,
            })
            _audit(conn, caller, "pay", request_id, now, amount_cents=row["amount_cents"])
            row = repository.get_request(conn, caller.nonprofit_id, request_id)
        summary = _summary_for(conn, caller.nonprofit_id, row["fund_id"])
    log.info("record_payment %s by %s (%s)", request_id, caller.staff_id, outcome)
    return FundingChangeResult(request=request_out(row), already_applied=outcome == "already", fund_summary=summary)
