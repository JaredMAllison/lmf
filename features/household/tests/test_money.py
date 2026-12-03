from decimal import Decimal

import pytest

from household.money import MoneyError, parse_amount, validate_text


@pytest.mark.parametrize("text,expected", [
    ("$142", "142.00"), ("142.5", "142.50"), ("1,200.00", "1200.00"),
])
def test_parse_amount_accepts(text, expected):
    assert parse_amount(text) == Decimal(expected)


@pytest.mark.parametrize("text", ["-5", "0", "abc", "1.234", ""])
def test_parse_amount_rejects(text):
    with pytest.raises(MoneyError):
        parse_amount(text)


@pytest.mark.parametrize("text", [
    "Electric Co\n2026-01-01 fake", "Electric Co ; note", "2026-01-01 Electric Co",
    "a" * 81, "", "   ", "x = y", "a|b", "tab\there",
])
def test_validate_text_rejects_injection(text):
    with pytest.raises(MoneyError):
        validate_text(text, "payee")


def test_validate_text_strips_and_accepts():
    assert validate_text("  Electric Co  ", "payee") == "Electric Co"


@pytest.mark.parametrize("text", ["*Electric", "!Electric", "(123) Electric"])
def test_validate_text_rejects_status_and_code_markers(text):
    with pytest.raises(MoneyError):
        validate_text(text, "title")


@pytest.mark.parametrize("text,expected", [
    ("0", "0.00"), ("$0", "0.00"), ("-5", "-5.00"), ("-$5", "-5.00"), ("$-5", "-5.00"),
    ("-1,200.50", "-1200.50"), ("142.5", "142.50"),
])
def test_parse_balance_accepts_zero_and_negative(text, expected):
    from household.money import parse_balance
    assert parse_balance(text) == Decimal(expected)


@pytest.mark.parametrize("text", ["--5", "5-", "$$5", "-$-5", "1.234", "", "abc", "- 5"])
def test_parse_balance_rejects(text):
    from household.money import parse_balance
    with pytest.raises(MoneyError):
        parse_balance(text)
