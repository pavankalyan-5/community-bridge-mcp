import pytest

from community_bridge.cli import main
from community_bridge.errors import AppError, ErrorCode
from community_bridge.money import format_cents, parse_amount


@pytest.mark.parametrize(
    "text,cents",
    [("300", 30000), ("300.5", 30050), ("300.00", 30000), ("0.01", 1), ("1000000.00", 100_000_000)],
)
def test_parse_amount_valid(text, cents):
    assert parse_amount(text) == cents


@pytest.mark.parametrize(
    "text",
    [
        "0", "0.00", "-5", "1.234", "abc", "", " 300", "300 ", "300.00\n", "٣٠٠",
        "1,000", "1e3", "1000000.01", "+5", ".5",
    ],
)
def test_parse_amount_invalid(text):
    with pytest.raises(AppError) as e:
        parse_amount(text)
    assert e.value.code is ErrorCode.VALIDATION_ERROR


@pytest.mark.parametrize("cents,text", [(30000, "300.00"), (1, "0.01"), (970000, "9700.00"), (0, "0.00")])
def test_format_cents(cents, text):
    assert format_cents(cents) == text


def test_app_error_payload():
    err = AppError(ErrorCode.NOT_FOUND, "Request not found.", {"request_id": "req_x"})
    assert err.to_payload() == {
        "error": {"code": "NOT_FOUND", "message": "Request not found.", "details": {"request_id": "req_x"}}
    }
    assert AppError(ErrorCode.FORBIDDEN, "no").to_payload() == {"error": {"code": "FORBIDDEN", "message": "no"}}


def test_cli_help_runs(capsys):
    with pytest.raises(SystemExit) as e:
        main(["--help"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert all(cmd in out for cmd in ("reset", "serve", "demo"))
