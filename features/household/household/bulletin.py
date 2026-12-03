"""House bulletin: plain text for pasting into a chat app.

It reports what was covered, never what is missing: no per-member balances, no shortfalls.
A member's name appears only as the payer of a bill ("paid by bob")."""
import csv
import io
import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from itertools import takewhile
from decimal import Decimal
from pathlib import Path

from household.bills import load_bills
from household.config import load_config
from household.journal import balance, format_amount, run_hledger
from household.reconcile import last_reconciled, open_mismatches

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]
MISMATCH_RE = re.compile(r"- \[ \] (\d{4}-\d{2}-\d{2}) stated .*, difference (-?\$[\d,]+\.\d{2})")
MEMBER_PREFIX = "equity:members:"
EXPENSE_PREFIX = "expenses:house:"
LOG_RE = re.compile(r"(\d{4}-\d{2}-\d{2})(?: (\d+))?")


def _journal(vault: Path) -> Path:
    return Path(vault) / "Ledger" / "house.journal"


def _log(vault: Path) -> Path:
    return Path(vault) / "Ledger" / "bulletins.log"


class BulletinError(Exception):
    pass


@dataclass
class Posted:
    """One bulletins.log line: the bulletin's date and the highest journal txnidx it saw.
    idx is None for old date-only lines, which fall back to the date filter."""
    on: date
    idx: int | None


def last_posted(vault: Path) -> Posted | None:
    path = _log(vault)
    if not path.exists():
        return None
    lines = [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not lines:
        return None
    m = LOG_RE.fullmatch(lines[-1])
    try:
        if not m:
            raise ValueError
        return Posted(date.fromisoformat(m.group(1)), int(m.group(2)) if m.group(2) else None)
    except ValueError as e:
        raise BulletinError(f"{path}: last line is not 'YYYY-MM-DD [txnidx]': "
                            f"{lines[-1]!r}") from e


def max_txnidx(vault: Path) -> int:
    """Highest transaction index in the journal. hledger numbers transactions in file
    order and the journal is append-only, so a later write always gets a higher index."""
    out = run_hledger(_journal(vault), "print", "-O", "csv")
    return max((int(row["txnidx"]) for row in csv.DictReader(io.StringIO(out))), default=0)


def record_posted(vault: Path, today: date) -> None:
    """Append 'today maxidx'; rewrite via temp + replace so a crash cannot leave a torn line."""
    last = last_posted(vault)
    if last is not None and today < last.on:
        raise BulletinError(f"last bulletin was posted {last.on.isoformat()}; "
                            f"refusing to record the earlier date {today.isoformat()}")
    idx = max_txnidx(vault)
    path = _log(vault)
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    if old and not old.endswith("\n"):
        old += "\n"
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(f"{old}{today.isoformat()} {idx}\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _long_date(d: date) -> str:
    return f"{WEEKDAYS[d.weekday()]}, {MONTHS[d.month - 1]} {d.day}"


def _short_date(d: date) -> str:
    return f"{MONTHS[d.month - 1][:3]} {d.day}"




def _clock(dt: datetime) -> str:
    hour = dt.hour % 12 or 12
    return f"{hour}:{dt.minute:02d} {'am' if dt.hour < 12 else 'pm'}"


def parse_rrule(rrule: str, start, tz: str):
    """household.events.parse_rrule, imported on first use (it needs dateutil)."""
    from household.events import parse_rrule as parse
    return parse(rrule, start, tz)


def _event_lines(vault: Path, today: date, days: int, tz: str) -> list[str]:
    """Events section body plus conflict/unreadable flags. Follows the note, never the .ics.
    Imported here, not at the top: only a vault with a timezone needs the calendar libraries."""
    from household.calsync import load_notes_tolerant
    events, errors = load_notes_tolerant(vault)
    lo = datetime.combine(today, time.min)
    hi = datetime.combine(today + timedelta(days=days), time.max)
    cap = days + 2  # per event: one a day plus slack; a pathological rule must not hang us
    found, warnings = [], []
    for ev in events:
        if ev.status != "confirmed":
            continue
        start = ev.start if isinstance(ev.start, datetime) else datetime.combine(ev.start, time.min)
        starts = [start]
        if ev.rrule:
            try:
                rule = parse_rrule(ev.rrule, ev.start, tz)
                # lazy: xafter yields in order, so stop at the first occurrence past hi
                got = list(takewhile(lambda s: s <= hi, rule.xafter(lo, count=cap + 1, inc=True)))
                if len(got) > cap:
                    warnings.append(f"⚠️ Showing the first {cap} of {ev.title}")
                starts = got[:cap]
            except Exception:  # one odd note must never break the bulletin
                warnings.append(f"⚠️ Could not read the repeat rule on {ev.title}")
                starts = [start]
        for s in starts:
            running = False
            if not ev.rrule and ev.end is not None and s < lo:
                end = ev.end if isinstance(ev.end, datetime) else datetime.combine(ev.end, time.min)
                running = end > lo
            if not (lo <= s <= hi or running):
                continue
            text = _short_date(s.date())
            if not ev.all_day:
                text += f" {_clock(s)}"
            text += f" · {ev.title}"
            if ev.location:
                text += f" · {ev.location}"
            if running:
                last = ev.end - timedelta(days=1) if ev.all_day else ev.end
                text += f" · through {_short_date(last.date() if isinstance(last, datetime) else last)}"
            found.append((s, ev.title, text))
    lines = [t for _, _, t in sorted(found)] or ["No events."]
    lines += warnings
    lines += [f"⚠️ Calendar conflict on {e.title} (seat to resolve)"
              for e in events if e.sync_conflict]
    lines += [f"⚠️ Unreadable event note: {p.name}" for p, _, _ in errors]
    return lines


SYNC_STALE_AFTER = timedelta(hours=2)
# vdirsyncer's closing "error:" lines say nothing about the cause; skip them
_BOILERPLATE = ("-vdebug", "--verbosity", "tasks failed")


def _sync_records(vault: Path) -> list[dict]:
    """`calendar sync` records from the run log, newest first. --no-network runs are left
    out: they never reach the calendar, so they can neither show nor clear a network
    problem. Unreadable lines are skipped; never raises."""
    try:
        text = (Path(vault) / "Logs" / "household.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    for raw in reversed(text.splitlines()):
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(rec, dict) or rec.get("command") != "calendar sync":
            continue
        args = rec.get("args")
        if isinstance(args, dict) and args.get("no_network"):
            continue
        out.append(rec)
    return out


def _when(rec: dict) -> str:
    return str(rec.get("ts", ""))[:16].replace("T", " ")


def _reason(message: str) -> str:
    """The last informative `error:` line, else the first line."""
    lines = [ln.strip() for ln in message.splitlines() if ln.strip()]
    errors = [ln for ln in lines if ln.lower().startswith("error:")
              and not any(b in ln for b in _BOILERPLATE)]
    return (errors[-1] if errors else lines[0] if lines else "see Logs/household.log")[:200]


def _last_sync_problem(records: list[dict]) -> str | None:
    """A flag line when the most recent networked `calendar sync` was refused or failed.
    A later successful one clears it."""
    if not records or records[0].get("status") not in ("refused", "error"):
        return None
    rec = records[0]
    outcome = rec.get("outcome") if isinstance(rec.get("outcome"), dict) else {}
    phase, code = outcome.get("phase"), outcome.get("vdirsyncer_exit_code")
    detail = ""
    if phase:
        detail = f" ({phase}" + (f", vdirsyncer exit {code}" if code is not None else "") + ")"
    verb = "was refused" if rec["status"] == "refused" else "failed"
    return (f"⚠️ Last calendar sync {verb} at {_when(rec)}{detail}: "
            f"{_reason(str(rec.get('message', '')))}")


def _stale_sync(records: list[dict], now: datetime, configured: bool) -> str | None:
    """A flag when no networked sync has succeeded for SYNC_STALE_AFTER (the timer may have
    stopped), or none ever has on a vault with a calendar configured."""
    last = next((r for r in records if r.get("status") == "ok"), None)
    if last is None:
        return "⚠️ Calendar has never synced (timer may be stopped)" if configured else None
    try:
        age = now - datetime.fromisoformat(str(last.get("ts")))
    except (ValueError, TypeError):    # unparseable or naive timestamp: say nothing
        return None
    if age <= SYNC_STALE_AFTER:
        return None
    return f"⚠️ Calendar last synced {_when(last)} (timer may be stopped)"


def _is_new(when: date, idx: int, last: Posted | None, today: date) -> bool:
    """Covered = not yet reported and not in the future. The last bulletin reported every
    transaction with date <= last.on and txnidx <= last.idx, so anything outside that box
    is new: a higher idx catches a payment recorded late with an earlier date, and a later
    date catches a future-dated entry that was skipped then and has now come due."""
    if when > today:
        return False
    if last is None:
        return True
    if last.idx is None:  # old date-only log line
        return when > last.on
    return idx > last.idx or when > last.on


def _covered(vault: Path, last: Posted | None, today: date, shared_account: str) -> list[str]:
    out = run_hledger(_journal(vault), "print", "expenses:house", "-O", "csv")
    txns: dict[str, list[dict]] = {}
    for row in csv.DictReader(io.StringIO(out)):
        txns.setdefault(row["txnidx"], []).append(row)
    lines = []
    for idx, rows in txns.items():
        when = date.fromisoformat(rows[0]["date"])
        if not _is_new(when, int(idx), last, today):
            continue
        expenses = [r for r in rows if r["account"].startswith(EXPENSE_PREFIX)]
        if not expenses:
            continue
        amount = sum((Decimal(r["amount"].replace(",", "")) for r in expenses), Decimal("0"))
        sources = {r["account"] for r in rows if not r["account"].startswith(EXPENSE_PREFIX)}
        text = f"{rows[0]['description']} · {format_amount(amount)}"
        if len(sources) == 1:
            source = next(iter(sources))
            if source == shared_account:
                text += " · paid by shared account"
            elif source.startswith(MEMBER_PREFIX):
                text += f" · paid by {source[len(MEMBER_PREFIX):]}"
        lines.append((when, text))
    return [text for _, text in sorted(lines, key=lambda t: t[0])]


def render_bulletin(vault: Path, today: date, days: int = 14,
                    now: datetime | None = None) -> str:
    """now: the current time, for the calendar staleness check (default: the clock)."""
    cfg = load_config(vault)
    now = now or datetime.now().astimezone()
    j = _journal(vault)
    out = [f"House bulletin — {_long_date(today)}", ""]
    rec = last_reconciled(vault)
    label = f"last reconciled {rec.isoformat()}" if rec else "not yet reconciled"
    out.append(f"Shared account: {format_amount(balance(j, cfg.shared_account, as_of=today))} ({label})")
    flags = []
    for line in open_mismatches(vault):
        m = MISMATCH_RE.fullmatch(line)
        if m:
            diff = format_amount(abs(Decimal(m.group(2).replace("$", "").replace(",", ""))))
            flags.append(f"⚠️ Bank and ledger disagree by {diff} since {m.group(1)}")
        else:  # flagged, never hidden: an unreadable line still raises the flag
            flags.append("⚠️ Bank and ledger disagree (see Ledger/mismatches.md)")
    if cfg.timezone:
        records = _sync_records(vault)
        flags += [f for f in (_last_sync_problem(records),
                              _stale_sync(records, now, bool(cfg.vdirsyncer_config))) if f]
    if flags:
        out += [""] + flags
    out += ["", f"Bills in the next {days} days:"]
    horizon = today + timedelta(days=days)
    due = sorted((b for b in load_bills(vault)
                  if b.status == "queued" and b.goal_date <= horizon),
                 key=lambda b: (b.goal_date, b.title))
    out += [f"{_short_date(b.goal_date)} · {b.title} · {format_amount(b.amount)}" for b in due] \
        or ["No bills due."]
    if cfg.timezone:
        out += ["", f"Events in the next {days} days:"] + _event_lines(vault, today, days, cfg.timezone)
    out += ["", "Covered since last bulletin:"]
    out += _covered(vault, last_posted(vault), today, cfg.shared_account) or ["Nothing new."]
    return "\n".join(out) + "\n"
