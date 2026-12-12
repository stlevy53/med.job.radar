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


# --------------------------------------------------------------------------- #
# Phase 5: job-seeker email
# --------------------------------------------------------------------------- #
import json as _json


def _job(title, employer="Labcorp", city="Seattle", county="King", source="jsearch", raw=None, status="open"):
    return {"position_title": title, "employer_name": employer, "city": city, "county": county,
            "source": source, "raw_json": _json.dumps(raw or {}), "status": status,
            "role_type": "full_time", "source_url": f"https://example.com/{title.replace(' ', '-')}"}


def _scan(*ops):
    r = ScanResult()
    r.new_openings = list(ops)
    return r


def test_email_groups_by_track_and_filters_like_dashboard():
    scan = _scan(
        _job("EMT Part Time", "Pioneer Human Services"),
        _job("Phlebotomist", raw={"salary": [24, 30, "HOUR"]}),
        _job("Volunteer EMT", "Vashon Island Fire & Rescue"),
        _job("Phlebotomist II", city="Juanita"),
        _job("Phlebotomist III", status="closed"),
    )
    subject, body = alerts.compose_message(scan, {"on_new_opening": True})
    assert subject == "Med Job Radar: 3 new jobs (1 EMT, 2 Phlebotomy)"
    assert "Volunteer EMT" not in body and "Phlebotomist III" not in body
    assert "EMT (1)" in body and "PHLEBOTOMY (2)" in body
    assert "Credential: MA-P · Pay: $24–$30/hr" in body
    assert "Kirkland" in body  # neighborhood mapped like the dashboard
    assert "stlevy53.github.io/med.job.radar" in body


def test_email_nothing_when_only_hidden_roles():
    scan = _scan(_job("Registered Nurse - ED"), _job("Volunteer EMT"))
    assert alerts.compose_message(scan, {"on_new_opening": True}) is None


def test_email_html_has_clickable_titles():
    html = alerts.compose_html(_scan(_job("Phlebotomist")), {"on_new_opening": True})
    assert '<a href="https://example.com/Phlebotomist">Phlebotomist</a>' in html


def test_default_triggers_are_new_only(monkeypatch):
    for k in ("SMTP_HOST", "SLACK_WEBHOOK_URL"):
        monkeypatch.delenv(k, raising=False)
    cfg = alerts.load_alert_config({})
    assert cfg.triggers == {"on_new_opening": True, "on_status_open": False, "on_deadline_change": False}


def test_send_email_attaches_html(monkeypatch):
    sent = {}

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self): pass
        def login(self, u, p): pass
        def send_message(self, msg): sent["msg"] = msg

    monkeypatch.setattr(alerts.smtplib, "SMTP", FakeSMTP)
    cfg = alerts.EmailConfig(enabled=True, host="h", port=587, use_tls=True, username="u",
                             password="p", from_addr="a@x", to_addrs=["b@x"])
    assert alerts.send_email(cfg, "s", "plain", "<p>html</p>")
    types = [part.get_content_type() for part in sent["msg"].iter_parts()]
    assert types == ["text/plain", "text/html"]


def test_example_placeholders_never_used(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.gmail.com")
    monkeypatch.delenv("ALERT_TO", raising=False)
    monkeypatch.delenv("ALERT_FROM", raising=False)
    monkeypatch.delenv("SMTP_USERNAME", raising=False)
    cfg = alerts.load_alert_config({"alerts": {"email": {
        "smtp_host": "smtp.example.com", "to_addrs": ["you@example.com"],
        "from_addr": "Med Job Radar <alerts@example.com>", "username": "alerts@example.com"}}})
    assert cfg.email.to_addrs == []
    assert cfg.email.from_addr is None and cfg.email.username is None
    assert not cfg.email.active  # no recipient -> nothing sent
