# sos_gateway

The rupture system's outbound channel, first slice (see `docs/specs/2026-05-27-rupture-system-design.md`).
It sends one short alert to every configured recipient over SMTP (Gmail, `smtp.gmail.com:465`).

- **One message per recipient,** in one SMTP session, so a bouncing address never blocks the others.
- **Delivered if any recipient accepted it.** `send` raises `SosError` only when none did; per-recipient
  failures go to stderr.
- **Text messages** go through the carrier's email-to-SMS gateway: list an address of the form
  `<number>@<carrier gateway domain>` as a recipient.
- Stdlib only (Python 3.11+).

## Config

```toml
smtp_secret = "~/.config/lmf/secrets/sos-smtp"             # line 1: sending address; line 2: app password
recipients_secret = "~/.config/lmf/secrets/sos-recipients"  # one address per line; '#' comments, blanks ok
```

Both secret files must be **mode 600**; a file readable by group or others is refused. The phone number
and the password live only in those files, never in the config, the repo, or an instance's notes.

## Use

```python
from sos_gateway import send_from_config
send_from_config(Path("~/.config/lmf/sos.toml"), "Marlin", "Marlin: the host stopped answering at 12:04.")
```

## Safety

- An SMTP error never echoes the server's reply text (an auth failure can quote credentials back).
- Recipients must be single bare addresses: commas, spaces, angle brackets are refused, so a recipients
  line can't fan out to extra addresses or inject headers.
- TLS with the default certificate verification; 20 s timeout.
