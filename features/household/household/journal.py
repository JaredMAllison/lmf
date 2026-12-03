"""hledger wrapper and the safe journal write. run_hledger is the only subprocess call."""
import csv
import io
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from household.money import has_control_char

ACCOUNT_RE = re.compile(r"^[a-z][a-z0-9-]*(:[a-z0-9-]+)*$")


class JournalError(Exception):
    pass


@dataclass
class Posting:
    account: str
    amount: Decimal | None = None
    assertion: Decimal | None = None  # balance assertion, rendered as "= $X"


@dataclass
class Transaction:
    date: date
    description: str
    postings: list[Posting] = field(default_factory=list)
    comment: str = ""


def run_hledger(journal: Path, *args: str) -> str:
    try:
        r = subprocess.run(["hledger", "-f", str(journal), *args],
                           capture_output=True, text=True, check=False)
    except OSError as e:
        raise JournalError(f"cannot run hledger: {e}") from e
    if r.returncode != 0:
        raise JournalError(r.stderr.strip() or f"hledger exited {r.returncode}")
    return r.stdout


def format_amount(amount: Decimal) -> str:
    sign = "-" if amount < 0 else ""
    return f"{sign}${abs(amount):,.2f}"


def render(txn: Transaction) -> str:
    # Defence in depth: callers validate, but a bad string must never become journal structure.
    for label, text in (("description", txn.description), ("comment", txn.comment)):
        if has_control_char(text):
            raise JournalError(f"{label} contains a control character")
    if not txn.description.strip():
        raise JournalError("description must not be empty")
    head = f"{txn.date.isoformat()} {txn.description.strip()}"
    if txn.comment.strip():
        head += f"  ; {txn.comment.strip()}"
    lines = [head]
    for p in txn.postings:
        if not ACCOUNT_RE.fullmatch(p.account):
            raise JournalError(f"invalid account name {p.account!r}")
        line = f"    {p.account}"
        if p.amount is not None:
            line += f"  {format_amount(p.amount)}"
        if p.assertion is not None:
            if not isinstance(p.assertion, Decimal) or not p.assertion.is_finite():
                raise JournalError("balance assertion must be a finite Decimal")
            line += f" = {format_amount(p.assertion)}"
        lines.append(line)
    return "\n".join(lines) + "\n"


def has_transactions(journal: Path) -> bool:
    return bool(run_hledger(journal, "print").strip())


def append_transactions(journal: Path, txns: list[Transaction]) -> None:
    """Write original + new transactions to a sibling temp file, check it with hledger,
    and replace the original only if the check passes."""
    journal = Path(journal)
    new_text = "\n".join(render(t) for t in txns)
    old_text = journal.read_text(encoding="utf-8")
    if old_text and not old_text.endswith("\n"):
        old_text += "\n"
    fd, tmp_name = tempfile.mkstemp(dir=journal.parent, prefix=".house-", suffix=".journal")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(old_text + "\n" + new_text)
            f.flush()
            os.fsync(f.fileno())  # data on disk before the rename makes it the journal
        shutil.copymode(journal, tmp)
        try:
            run_hledger(tmp, "check", "accounts", "commodities")
        except JournalError as e:
            # The operator only knows the real journal; never show them the temp name.
            raise JournalError(str(e).replace(str(tmp), str(journal))) from None
        os.replace(tmp, journal)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def balance(journal: Path, account: str, as_of: date | None = None) -> Decimal:
    if not ACCOUNT_RE.fullmatch(account):
        raise JournalError(f"invalid account name {account!r}")
    args = ["bal", f"acct:^{account}$", "--flat", "-N", "-O", "csv"]
    if as_of is not None:
        args += ["-e", (as_of + timedelta(days=1)).isoformat()]
    out = run_hledger(journal, *args)
    total = Decimal("0")
    for row in list(csv.reader(io.StringIO(out)))[1:]:
        if len(row) >= 2 and row[0] == account:
            total += Decimal(row[1].replace("$", "").replace(",", ""))
    return total
