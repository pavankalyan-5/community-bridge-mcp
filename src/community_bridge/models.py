"""Pydantic output models; these become each tool's MCP output schema (NFR-5)."""

from enum import StrEnum

from pydantic import BaseModel

from .money import format_cents


class Purpose(StrEnum):
    RENT = "rent"
    UTILITIES = "utilities"
    TRANSPORTATION = "transportation"
    OTHER = "other"


class Status(StrEnum):
    PENDING = "Pending"
    APPROVED = "Approved"
    REJECTED = "Rejected"
    PAID = "Paid"


class Money(BaseModel):
    cents: int
    display: str

    @classmethod
    def of(cls, cents: int) -> "Money":
        return cls(cents=cents, display=format_cents(cents))


class PaymentInfo(BaseModel):
    id: str
    recorded_by: str
    recorded_at: str


class RequestOut(BaseModel):
    id: str
    participant_id: str
    fund_id: str
    purpose_category: Purpose
    description: str | None
    amount: Money
    status: Status
    client_request_id: str | None
    created_by: str
    created_at: str
    decided_by: str | None
    decided_at: str | None
    decision_note: str | None
    payment: PaymentInfo | None


class FundSummary(BaseModel):
    fund_id: str
    name: str
    allocation: Money
    committed: Money
    paid: Money
    available: Money
    pending_requested: Money


class Totals(BaseModel):
    allocation: Money
    committed: Money
    paid: Money
    available: Money
    pending_requested: Money


class WhoAmIOut(BaseModel):
    staff_id: str
    display_name: str
    role: str
    nonprofit_id: str
    nonprofit_name: str


class ParticipantOut(BaseModel):
    id: str
    first_name: str
    last_name: str
    city: str


class ParticipantsOut(BaseModel):
    participants: list[ParticipantOut]


class FundOut(BaseModel):
    id: str
    name: str
    allocation: Money


class FundsOut(BaseModel):
    funds: list[FundOut]


class RequestResult(BaseModel):
    request: RequestOut
    already_applied: bool


class FundingChangeResult(BaseModel):
    request: RequestOut
    already_applied: bool
    fund_summary: FundSummary


class GetRequestOut(BaseModel):
    request: RequestOut


class RequestsOut(BaseModel):
    requests: list[RequestOut]
    total: int


class FundingSummaryOut(BaseModel):
    funds: list[FundSummary]
    totals: Totals
