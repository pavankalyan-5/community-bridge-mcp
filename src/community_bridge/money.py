"""Exact USD amounts as integer cents (BR-7). No floats anywhere."""

import re

from .errors import AppError, ErrorCode

MAX_CENTS = 100_000_000  # $1,000,000.00
_AMOUNT_RE = re.compile(r"[0-9]{1,7}(\.[0-9]{1,2})?")


def parse_amount(text: str) -> int:
    """Parse a USD amount string like "300.00" into cents. Raises VALIDATION_ERROR."""
    if not isinstance(text, str) or _AMOUNT_RE.fullmatch(text) is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            'Amount must be a positive USD string with up to 2 decimals, e.g. "300.00".',
            {"field": "amount"},
        )
    whole, _, frac = text.partition(".")
    cents = int(whole) * 100 + int(frac.ljust(2, "0") or "0")
    if not 1 <= cents <= MAX_CENTS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "Amount must be between 0.01 and 1000000.00.",
            {"field": "amount"},
        )
    return cents


def format_cents(cents: int) -> str:
    whole, frac = divmod(cents, 100)
    return f"{whole}.{frac:02d}"
