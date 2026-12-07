"""sos_gateway: send one short alert to every configured recipient over SMTP.

The rupture system's outbound channel (first slice). One message per recipient,
so a bouncing carrier email-to-SMS address never blocks the plain email. A send
counts as delivered if any recipient accepted it; it raises only if none did.
Stdlib only.

Config (TOML):
    smtp_secret = "~/.config/lmf/secrets/sos-smtp"            # line 1 address, line 2 app password
    recipients_secret = "~/.config/lmf/secrets/sos-recipients" # one address per line, '#' comments
Both secret files must be mode 600 (no group or other access).
"""
from __future__ import annotations

import re
import smtplib
import ssl
import stat
import sys
import tomllib
from email.message import EmailMessage
from pathlib import Path

SMTP_HOST, SMTP_PORT = "smtp.gmail.com", 465
_ADDRESS = re.compile(r"[^\s,;<>@]+@[^\s,;<>@]+")


class SosError(Exception):
    """Nothing was delivered, or the configuration is unusable."""


def _ssl_factory(host: str, port: int) -> smtplib.SMTP_SSL:
    return smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=20)


_DEFAULT_FACTORY = _ssl_factory


def send(subject: str, body: str, sender: str, password: str, recipients: list[str],
         smtp_factory=None) -> int:
    """Send body to each recipient in one SMTP session; return how many accepted."""
    factory = smtp_factory or _DEFAULT_FACTORY
    sent, failures = 0, []
    try:
        with factory(SMTP_HOST, SMTP_PORT) as smtp:
            smtp.login(sender, password)
            for to in recipients:
                msg = EmailMessage()
                msg["From"], msg["To"], msg["Subject"] = sender, to, subject
                msg.set_content(body)
                try:
                    smtp.send_message(msg)
                    sent += 1
                except smtplib.SMTPException as e:
                    failures.append(f"{to}: {type(e).__name__}")
    except (smtplib.SMTPException, OSError) as e:
        # Never echo the server's text: an auth error can quote the credentials back.
        raise SosError(f"SMTP session failed ({type(e).__name__})") from None
    for f in failures:
        print(f"sos_gateway: not delivered to {f}", file=sys.stderr)
    if sent == 0:
        raise SosError("no recipient accepted the message")
    return sent


def _read_secret(path: Path, label: str) -> list[str]:
    try:
        st = path.stat()
    except OSError:
        raise SosError(f"{label} secret missing: {path}") from None
    if st.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise SosError(f"{label} secret {path} is readable by others; chmod 600 it")
    return [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines()]


def send_from_config(config_path: Path, subject: str, body: str) -> int:
    """Load the TOML config and its two secret files, then send."""
    cfg = tomllib.loads(Path(config_path).expanduser().read_text(encoding="utf-8"))
    smtp = [x for x in _read_secret(Path(cfg["smtp_secret"]).expanduser(), "smtp") if x]
    if len(smtp) < 2:
        raise SosError("smtp secret needs the address on line 1 and the app password on line 2")
    recipients = [x for x in _read_secret(Path(cfg["recipients_secret"]).expanduser(), "recipients")
                  if x and not x.startswith("#")]
    bad = [r for r in recipients if not _ADDRESS.fullmatch(r)]
    if bad or not recipients:
        raise SosError(f"recipients secret has {len(bad)} malformed line(s)" if bad else "no recipients")
    return send(subject, body, smtp[0], smtp[1], recipients)
