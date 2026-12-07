"""sos_gateway: one message per recipient over SMTP; success if any recipient accepts."""
import os
import smtplib
import sys
from pathlib import Path

import pytest

import importlib.util

# Load by path: the feature directory is itself a package named sos_gateway.
_spec = importlib.util.spec_from_file_location(
    "sos_gateway_under_test", Path(__file__).resolve().parent.parent / "sos_gateway.py")
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)


class FakeSMTP:
    """Records what would be sent; refuses listed recipients; can fail login."""
    def __init__(self, refuse=(), login_fails=False):
        self.refuse, self.login_fails, self.sent, self.user = set(refuse), login_fails, [], None

    def __call__(self, host, port):
        assert (host, port) == ("smtp.gmail.com", 465)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, user, password):
        if self.login_fails:
            raise smtplib.SMTPAuthenticationError(535, b"bad credentials " + password.encode())
        self.user = user

    def send_message(self, msg):
        to = msg["To"]
        if to in self.refuse:
            raise smtplib.SMTPRecipientsRefused({to: (550, b"no")})
        self.sent.append(msg)


def test_sends_each_recipient():
    f = FakeSMTP()
    n = sg.send("Alert", "host stopped", "me@x.invalid", "pw", ["a@x.invalid", "b@x.invalid"], smtp_factory=f)
    assert n == 2 and [m["To"] for m in f.sent] == ["a@x.invalid", "b@x.invalid"]
    assert all(m["From"] == "me@x.invalid" and m["Subject"] == "Alert" for m in f.sent)
    assert f.sent[0].get_content().strip() == "host stopped"


def test_one_recipient_fails_others_sent():
    f = FakeSMTP(refuse={"a@x.invalid"})
    assert sg.send("s", "b", "me@x.invalid", "pw", ["a@x.invalid", "b@x.invalid"], smtp_factory=f) == 1


def test_all_fail_raises():
    f = FakeSMTP(refuse={"a@x.invalid", "b@x.invalid"})
    with pytest.raises(sg.SosError):
        sg.send("s", "b", "me@x.invalid", "pw", ["a@x.invalid", "b@x.invalid"], smtp_factory=f)


def test_login_failure_raises_without_password_in_message():
    with pytest.raises(sg.SosError) as e:
        sg.send("s", "b", "me@x.invalid", "hunter2secret", ["a@x.invalid"], smtp_factory=FakeSMTP(login_fails=True))
    assert "hunter2secret" not in str(e.value)


def _config(tmp_path, smtp_mode=0o600, rec_mode=0o600, recipients="a@x.invalid\n"):
    smtp = tmp_path / "smtp"; smtp.write_text("me@x.invalid\npw\n"); smtp.chmod(smtp_mode)
    rec = tmp_path / "rec"; rec.write_text(recipients); rec.chmod(rec_mode)
    cfg = tmp_path / "sos.toml"
    cfg.write_text(f'smtp_secret = "{smtp}"\nrecipients_secret = "{rec}"\n')
    return cfg


def test_secret_file_permissions(tmp_path, monkeypatch):
    f = FakeSMTP()
    monkeypatch.setattr(sg, "_DEFAULT_FACTORY", f)
    with pytest.raises(sg.SosError, match="smtp"):
        sg.send_from_config(_config(tmp_path, smtp_mode=0o644), "s", "b")
    assert sg.send_from_config(_config(tmp_path), "s", "b") == 1


def test_recipients_file_comments_and_blanks(tmp_path, monkeypatch):
    f = FakeSMTP()
    monkeypatch.setattr(sg, "_DEFAULT_FACTORY", f)
    cfg = _config(tmp_path, recipients="# phone\n\na@x.invalid\n  b@x.invalid  \n")
    assert sg.send_from_config(cfg, "s", "b") == 2
    for bad in ("a@x.invalid, c@y.invalid\n", "a b@x.invalid\n", "no-at-sign\n"):
        with pytest.raises(sg.SosError):
            sg.send_from_config(_config(tmp_path, recipients=bad), "s", "b")
