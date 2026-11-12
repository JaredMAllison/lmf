"""Money and free-text validation. Money is Decimal, never float."""
import re
import unicodedata
from decimal import Decimal, InvalidOperation

AMOUNT_RE = re.compile(r"^\$?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?$")
# A stated balance may be zero or negative (an overdrawn account): -5, -$5, $-5, $0.
BALANCE_RE = re.compile(r"^(-\$?|\$-?)?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?$")
DATE_LIKE_RE = re.compile(r"^\d{4}[-/.]")
MAX_TEXT = 80
CENT = Decimal("0.01")


class MoneyError(ValueError):
    pass


def parse_amount(text: str) -> Decimal:
    """'$142', '142.5', '1,200.00' -> Decimal at two places. Rejects zero, negatives, junk."""
    raw = (text or "").strip()
    m = AMOUNT_RE.fullmatch(raw)
    if not m:
        raise MoneyError(f"not a valid amount: {text!r}")
    digits = raw.lstrip("$").replace(",", "")
    if "." in digits and len(digits.split(".")[1]) > 2:
        raise MoneyError(f"more than 2 decimal places: {text!r}")
    try:
        value = Decimal(digits).quantize(CENT)
    except InvalidOperation as e:
        raise MoneyError(f"not a valid amount: {text!r}") from e
    if value <= 0:
        raise MoneyError(f"amount must be greater than zero: {text!r}")
    return value


def parse_balance(text: str) -> Decimal:
    """A bank balance: like parse_amount, but zero and negatives are allowed.
    Used only for `open --balance` and `reconcile --balance`."""
    raw = (text or "").strip()
    if not BALANCE_RE.fullmatch(raw):
        raise MoneyError(f"not a valid balance: {text!r}")
    negative = "-" in raw
    digits = raw.replace("$", "").replace("-", "").replace(",", "")
    if "." in digits and len(digits.split(".")[1]) > 2:
        raise MoneyError(f"more than 2 decimal places: {text!r}")
    try:
        value = Decimal(digits).quantize(CENT)
    except InvalidOperation as e:
        raise MoneyError(f"not a valid balance: {text!r}") from e
    return -value if negative and value else value


def has_control_char(text: str) -> bool:
    # Cc covers \n \r \t NUL; Zl/Zp are Unicode line/paragraph separators.
    return any(unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in text)


def validate_text(text: str, field: str) -> str:
    """Free text bound for the journal. hledger would read a newline, ';', '=', '|' or a
    leading date, status mark or code as structure, so all are refused before any write."""
    value = (text or "").strip()
    if not value:
        raise MoneyError(f"{field} must not be empty")
    if len(value) > MAX_TEXT:
        raise MoneyError(f"{field} is longer than {MAX_TEXT} characters")
    if has_control_char(value):
        raise MoneyError(f"{field} contains a control character")
    if any(c in value for c in ";=|"):
        raise MoneyError(f"{field} must not contain ';', '=' or '|'")
    if DATE_LIKE_RE.match(value):
        raise MoneyError(f"{field} must not start with a date")
    if value[0] in "*!(":
        # hledger reads a leading '*' or '!' as a status mark and '(...)' as a code.
        raise MoneyError(f"{field} must not start with '*', '!' or '('")
    return value
