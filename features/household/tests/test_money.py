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
