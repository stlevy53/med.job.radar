"""Alert tests (app-layer worker).

Covers config resolution, message composition, the unconfigured no-op path,
and email/Slack dispatch with smtplib/requests monkeypatched (no network).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from radar import alerts
from radar.pipeline import ChangedOpening, ScanResult


def _scan_with_new() -> ScanResult:
    result = ScanResult()
    result.new_openings = [
        {
            "employer_name": "Harborview Medical Center",
            "position_title": "Phlebotomist",
            "role_type": "full_time",
            "status": "open",
            "city": "Seattle",
            "county": "King",
            "application_deadline": "2026-08-15",
            "source_url": "https://example.com/seattle",
        }
    ]
    return result


def _scan_with_change() -> ScanResult:
    result = ScanResult()
    result.changed_openings = [
        ChangedOpening(
            uid="abc",
            opening={
                "employer_name": "Everett Clinic",
                "position_title": "Lateral FF",
                "source_url": "https://example.com/tacoma",
            },
            changed_fields={"status": ("upcoming", "open")},
        )
    ]
    return result


def test_unconfigured_is_inactive():
    config = alerts.load_alert_config(settings={})
    assert config.email.active is False
    assert config.slack.active is False
    assert config.any_active is False


def test_send_alerts_noop_when_unconfigured():
    config = alerts.load_alert_config(settings={})
    result = alerts.send_alerts(_scan_with_new(), config)
    assert result["email"] is False
    assert result["slack"] is False
    assert result["reason"] == "unconfigured"


def test_compose_message_none_when_nothing():
    empty = ScanResult()
    triggers = {"on_new_opening": True, "on_status_open": True, "on_deadline_change": True}
    assert alerts.compose_message(empty, triggers) is None


def test_compose_message_includes_new_and_changed():
    result = _scan_with_new()
    result.changed_openings = _scan_with_change().changed_openings
    triggers = {"on_new_opening": True, "on_status_open": True, "on_deadline_change": True}
    composed = alerts.compose_message(result, triggers)
    assert composed is not None
    subject, body = composed
    assert "1 new" in subject and "1 changed" in subject
    assert "Harborview Medical Center" in body
    assert "Everett Clinic" in body
    assert "status: upcoming -> open" in body


def test_triggers_can_suppress_new():
    result = _scan_with_new()
    triggers = {"on_new_opening": False, "on_status_open": True, "on_deadline_change": True}
    assert alerts.compose_message(result, triggers) is None


def test_send_email_monkeypatched(monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            self.host = host

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self):
            pass

        def login(self, user, password):
            pass

        def send_message(self, msg):
            sent.append(msg)

    monkeypatch.setattr(alerts.smtplib, "SMTP", FakeSMTP)

    cfg = alerts.EmailConfig(
        enabled=True,
        host="smtp.test",
        port=587,
        use_tls=True,
        username="u",
        password="p",
        from_addr="from@test",
        to_addrs=["to@test"],
    )
    assert cfg.active is True
    ok = alerts.send_email(cfg, "subject", "body")
    assert ok is True
    assert len(sent) == 1
    assert sent[0]["To"] == "to@test"


def test_send_slack_monkeypatched(monkeypatch):
    calls = []

    class FakeResp:
        def raise_for_status(self):
            pass

    def fake_post(url, json=None, timeout=None):
        calls.append((url, json))
        return FakeResp()

    monkeypatch.setattr("requests.post", fake_post)

    cfg = alerts.SlackConfig(enabled=True, webhook_url="https://hooks.test/abc")
    ok = alerts.send_slack(cfg, "hello")
    assert ok is True
    assert calls[0][0] == "https://hooks.test/abc"
    assert calls[0][1] == {"text": "hello"}


def test_send_alerts_dispatches_both(monkeypatch):
    sent_email = []
    slack_calls = []

    class FakeSMTP:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self):
            pass

        def login(self, *a):
            pass

        def send_message(self, msg):
            sent_email.append(msg)

    class FakeResp:
        def raise_for_status(self):
            pass

    monkeypatch.setattr(alerts.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr("requests.post", lambda url, json=None, timeout=None: slack_calls.append(url) or FakeResp())

    config = alerts.AlertConfig(
        email=alerts.EmailConfig(enabled=True, host="smtp.test", to_addrs=["to@test"], from_addr="f@test"),
        slack=alerts.SlackConfig(enabled=True, webhook_url="https://hooks.test/x"),
    )
    result = alerts.send_alerts(_scan_with_new(), config)
    assert result["email"] is True
    assert result["slack"] is True
    assert len(sent_email) == 1
    assert len(slack_calls) == 1
