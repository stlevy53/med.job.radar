"""Email (SMTP) and Slack webhook alerts for Med Job Radar.

The pipeline builds a :class:`~radar.pipeline.ScanResult` diff each run and
hands it here. :func:`send_alerts` composes a concise human-readable summary of
newly-appeared openings and changed deadlines/status and delivers it via any
configured channel (SMTP email and/or a Slack incoming webhook).

Both channels are **opt-in and config-driven**: with nothing configured (the
default) alert sending is a logged no-op. Alert delivery never raises — a
broken SMTP server or Slack endpoint must never abort a scan — failures are
logged and swallowed.

Configuration is read from ``config/settings.yaml`` (see
``config/settings.example.yaml``) with secrets overridable from ``.env`` (see
``.env.example``). Env vars win over YAML.
"""

from __future__ import annotations

import logging
import smtplib
from dataclasses import dataclass, field
from datetime import date
from email.message import EmailMessage
from typing import TYPE_CHECKING, Any, Optional

from . import config as _config

if TYPE_CHECKING:  # pragma: no cover - typing only, avoids circular import
    from .pipeline import ScanResult

logger = logging.getLogger("radar.alerts")

#: Fields whose change should surface under the "deadline change" trigger.
DEADLINE_FIELDS: frozenset[str] = frozenset({"application_deadline"})


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
@dataclass
class EmailConfig:
    """Resolved SMTP email settings. ``active`` gates whether we send."""

    enabled: bool = False
    host: Optional[str] = None
    port: int = 587
    use_tls: bool = True
    username: Optional[str] = None
    password: Optional[str] = None
    from_addr: Optional[str] = None
    to_addrs: list[str] = field(default_factory=list)

    @property
    def active(self) -> bool:
        return self.enabled and bool(self.host) and bool(self.to_addrs)


@dataclass
class SlackConfig:
    """Resolved Slack incoming-webhook settings."""

    enabled: bool = False
    webhook_url: Optional[str] = None

    @property
    def active(self) -> bool:
        return self.enabled and bool(self.webhook_url)


@dataclass
class AlertConfig:
    """Top-level alert configuration (email + slack + trigger toggles)."""

    email: EmailConfig = field(default_factory=EmailConfig)
    slack: SlackConfig = field(default_factory=SlackConfig)
    triggers: dict[str, bool] = field(
        default_factory=lambda: {
            "on_new_opening": True,
            "on_status_open": True,
            "on_deadline_change": True,
        }
    )

    @property
    def any_active(self) -> bool:
        return self.email.active or self.slack.active


def _split_addrs(value: Any) -> list[str]:
    """Coerce a comma-separated string or list into a clean address list."""

    if not value:
        return []
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    return [str(part).strip() for part in value if str(part).strip()]


def _not_placeholder(value: Any) -> Any:
    """Return ``value`` unless it is an example.com placeholder."""

    if isinstance(value, str) and "example.com" in value.lower():
        return None
    return value


def load_alert_config(settings: Optional[dict[str, Any]] = None) -> AlertConfig:
    """Build an :class:`AlertConfig` from ``settings.yaml`` + ``.env``.

    Env vars (``SMTP_*``, ``ALERT_*``, ``SLACK_WEBHOOK_URL``) override the
    matching YAML keys. A channel is *active* only when it is enabled and has
    the fields it needs, so an unconfigured install sends nothing.
    """

    _config.load_env()
    if settings is None:
        settings = _config.load_settings()

    alerts = (settings or {}).get("alerts", {}) or {}
    email_yaml = alerts.get("email", {}) or {}
    slack_yaml = alerts.get("slack", {}) or {}
    triggers_yaml = alerts.get("triggers", {}) or {}

    # ---- Email (env overrides yaml) ---- #
    # load_settings falls back to settings.example.yaml, whose placeholder
    # host/addresses (example.com) must never be used for real mail.
    host = _not_placeholder(_config.env("SMTP_HOST", email_yaml.get("smtp_host")))
    port_raw = _config.env("SMTP_PORT")
    port = int(port_raw) if port_raw else int(email_yaml.get("smtp_port", 587) or 587)
    use_tls = (
        _config.env_bool("SMTP_USE_TLS", True)
        if _config.env("SMTP_USE_TLS") is not None
        else bool(email_yaml.get("use_tls", True))
    )
    username = _not_placeholder(_config.env("SMTP_USERNAME", email_yaml.get("username")))
    password = _config.env("SMTP_PASSWORD", email_yaml.get("password"))
    from_addr = _not_placeholder(_config.env("ALERT_FROM", email_yaml.get("from_addr")))
    to_addrs = [
        a for a in (_split_addrs(_config.env("ALERT_TO")) or _split_addrs(email_yaml.get("to_addrs")))
        if _not_placeholder(a)
    ]
    # Enabled if the YAML flag is on, or the user supplied SMTP creds via .env.
    email_enabled = bool(email_yaml.get("enabled", False)) or (
        _config.env("SMTP_HOST") is not None
    )

    email = EmailConfig(
        enabled=email_enabled,
        host=host,
        port=port,
        use_tls=use_tls,
        username=username,
        password=password,
        from_addr=from_addr or username,
        to_addrs=to_addrs,
    )

    # ---- Slack (env overrides yaml) ---- #
    webhook = _config.env("SLACK_WEBHOOK_URL", slack_yaml.get("webhook_url"))
    slack_enabled = bool(slack_yaml.get("enabled", False)) or (
        _config.env("SLACK_WEBHOOK_URL") is not None
    )
    slack = SlackConfig(enabled=slack_enabled, webhook_url=webhook)

    triggers = {
        "on_new_opening": bool(triggers_yaml.get("on_new_opening", True)),
        # A job seeker wants new postings; status/deadline churn is noise, so
        # those are off unless settings.yaml turns them on.
        "on_status_open": bool(triggers_yaml.get("on_status_open", False)),
        "on_deadline_change": bool(triggers_yaml.get("on_deadline_change", False)),
    }

    return AlertConfig(email=email, slack=slack, triggers=triggers)


# --------------------------------------------------------------------------- #
# Message composition
# --------------------------------------------------------------------------- #
def _fmt_deadline(opening: dict[str, Any]) -> str:
    """Return a short 'nearest deadline' string for an opening dict."""

    app = opening.get("application_deadline")
    return f"apply by {app}" if app else "no deadline listed"


def _relevant_changes(
    changed: "Any", triggers: dict[str, bool]
) -> dict[str, tuple[Any, Any]]:
    """Filter a changed opening's fields down to the enabled triggers."""

    fields = getattr(changed, "changed_fields", {}) or {}
    keep: dict[str, tuple[Any, Any]] = {}
    for name, delta in fields.items():
        if name == "status" and triggers.get("on_status_open", True):
            keep[name] = delta
        elif name in DEADLINE_FIELDS and triggers.get("on_deadline_change", True):
            keep[name] = delta
    return keep


DASHBOARD_URL = "https://stlevy53.github.io/med.job.radar/"

_SECTIONS = (("emt", "EMT"), ("phlebotomy", "Phlebotomy"), ("both", "EMT + Phlebotomy"))


def _dashboard_url() -> str:
    return _config.env("DASHBOARD_URL", DASHBOARD_URL) or DASHBOARD_URL


def _enrich(op: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Add track/credential/pay; None if the role filter would hide it."""

    from .locations import normalize_city
    from .pay import format_pay
    from .roles import classify

    role = classify(op.get("position_title"), op.get("employer_name"))
    if not role.shown or (op.get("status") or "").lower() == "closed":
        return None
    out = dict(op)
    out["track"] = role.track_key
    out["credential"] = role.credential
    out["pay"] = format_pay(op.get("source"), op.get("raw_json"))
    out["city"] = normalize_city(op.get("city"), op.get("county"))
    return out


def _new_by_track(scan_result: "ScanResult", triggers: dict[str, bool]) -> dict[str, list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = {k: [] for k, _ in _SECTIONS}
    if not triggers.get("on_new_opening", True):
        return groups
    for op in getattr(scan_result, "new_openings", []) or []:
        e = _enrich(op)
        if e:
            groups[e["track"]].append(e)
    for items in groups.values():
        items.sort(key=lambda o: ((o.get("city") or ""), o.get("employer_name") or ""))
    return groups


def _detail_line(op: dict[str, Any]) -> str:
    parts = [op.get("city") or "Location not listed"]
    if op.get("credential"):
        parts.append(f"Credential: {op['credential']}")
    if op.get("pay"):
        parts.append(f"Pay: {op['pay']}")
    if op.get("role_type") and op["role_type"] != "other":
        parts.append(str(op["role_type"]).replace("_", " "))
    if op.get("application_deadline"):
        parts.append(_fmt_deadline(op))
    return " · ".join(parts)


def compose_message(
    scan_result: "ScanResult", triggers: Optional[dict[str, bool]] = None
) -> Optional[tuple[str, str]]:
    """Return ``(subject, body)`` for the email, or ``None`` if nothing to send.

    New postings are grouped by track. Every posting goes through the same
    role filter as the dashboard, so the email never lists a job the site
    hides. Changed postings are included only when their triggers are on.
    """

    triggers = triggers or {}
    groups = _new_by_track(scan_result, triggers)
    n_new = sum(len(v) for v in groups.values())

    changed_pairs: list[tuple[Any, dict[str, tuple[Any, Any]]]] = []
    for changed in getattr(scan_result, "changed_openings", []) or []:
        relevant = _relevant_changes(changed, triggers)
        if relevant:
            changed_pairs.append((changed, relevant))

    if not n_new and not changed_pairs:
        return None

    counts = ", ".join(f"{len(groups[k])} {label}" for k, label in _SECTIONS if groups[k])
    subject = f"Med Job Radar: {n_new} new job{'s' if n_new != 1 else ''}"
    if counts:
        subject += f" ({counts})"
    if changed_pairs:
        subject += f", {len(changed_pairs)} changed"

    lines: list[str] = [
        f"New EMT and phlebotomy postings in King and Snohomish counties.",
        f"Full list with filters: {_dashboard_url()}",
        "",
    ]
    for key, label in _SECTIONS:
        items = groups[key]
        if not items:
            continue
        lines.append(f"{label.upper()} ({len(items)})")
        lines.append("-" * 40)
        for op in items:
            lines.append(f"- {op.get('position_title', '?')} | {op.get('employer_name', '?')}")
            lines.append(f"    {_detail_line(op)}")
            if op.get("source_url"):
                lines.append(f"    Apply: {op['source_url']}")
        lines.append("")

    if changed_pairs:
        lines.append(f"CHANGED ({len(changed_pairs)})")
        lines.append("-" * 40)
        for changed, relevant in changed_pairs:
            op = getattr(changed, "opening", {}) or {}
            lines.append(f"- {op.get('position_title', '?')} | {op.get('employer_name', '?')}")
            for name, (old, new) in relevant.items():
                lines.append(f"    {name}: {old} -> {new}")
            if op.get("source_url"):
                lines.append(f"    {op['source_url']}")
        lines.append("")

    lines.append("Credentials are a best guess from the job title; check each posting.")
    return subject, "\n".join(lines).rstrip() + "\n"


def compose_html(scan_result: "ScanResult", triggers: Optional[dict[str, bool]] = None) -> Optional[str]:
    """HTML version of the new-postings email (clickable titles), or None."""

    from html import escape

    groups = _new_by_track(scan_result, triggers or {})
    if not any(groups.values()):
        return None
    url = escape(_dashboard_url())
    out = [
        '<div style="font-family:-apple-system,Segoe UI,Arial,sans-serif;font-size:15px;line-height:1.45;color:#111">',
        f'<p>New EMT and phlebotomy postings in King and Snohomish counties. '
        f'<a href="{url}">Open the full list</a>.</p>',
    ]
    for key, label in _SECTIONS:
        items = groups[key]
        if not items:
            continue
        out.append(f'<h3 style="margin:18px 0 6px">{escape(label)} ({len(items)})</h3>')
        for op in items:
            title = escape(op.get("position_title") or "?")
            link = escape(op.get("source_url") or "")
            head = f'<a href="{link}">{title}</a>' if link else title
            out.append(
                f'<p style="margin:0 0 10px"><b>{head}</b><br>'
                f'{escape(op.get("employer_name") or "?")}<br>'
                f'<span style="color:#555">{escape(_detail_line(op))}</span></p>'
            )
    out.append('<p style="color:#777;font-size:13px">Credentials are a best guess from the job title; '
               'check each posting. Pay is shown only when the employer states it.</p></div>')
    return "".join(out)


# --------------------------------------------------------------------------- #
# Channels
# --------------------------------------------------------------------------- #
def send_email(cfg: EmailConfig, subject: str, body: str, html: Optional[str] = None) -> bool:
    """Send ``body`` via SMTP. Returns ``True`` on success, ``False`` otherwise.

    Never raises; SMTP failures are logged and reported as ``False``.
    """

    if not cfg.active:
        return False
    try:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = cfg.from_addr or (cfg.username or "med-job-radar@localhost")
        msg["To"] = ", ".join(cfg.to_addrs)
        msg.set_content(body)
        if html:
            msg.add_alternative(html, subtype="html")

        with smtplib.SMTP(cfg.host, cfg.port, timeout=30) as server:
            if cfg.use_tls:
                server.starttls()
            if cfg.username and cfg.password:
                server.login(cfg.username, cfg.password)
            server.send_message(msg)
        logger.info("Sent email alert to %s", ", ".join(cfg.to_addrs))
        return True
    except Exception:  # noqa: BLE001 - alerts must never abort a scan
        logger.exception("Failed to send email alert")
        return False


def send_slack(cfg: SlackConfig, text: str) -> bool:
    """POST ``text`` to a Slack incoming webhook. Returns success as a bool."""

    if not cfg.active:
        return False
    try:
        import requests

        resp = requests.post(cfg.webhook_url, json={"text": text}, timeout=30)
        resp.raise_for_status()
        logger.info("Sent Slack alert")
        return True
    except Exception:  # noqa: BLE001 - alerts must never abort a scan
        logger.exception("Failed to send Slack alert")
        return False


def send_alerts(
    scan_result: "ScanResult", config: Optional[AlertConfig] = None
) -> dict[str, Any]:
    """Compose and dispatch alerts for a scan result across all channels.

    Returns a small summary dict ``{"email": bool, "slack": bool,
    "reason": str | None}``. It is a no-op (logged) when nothing is configured
    or when the scan produced nothing new/changed. Never raises.
    """

    result = {"email": False, "slack": False, "reason": None}
    try:
        if config is None:
            config = load_alert_config()

        if not config.any_active:
            logger.info("Alerts not configured; skipping (no email/slack channel).")
            result["reason"] = "unconfigured"
            return result

        composed = compose_message(scan_result, config.triggers)
        if composed is None:
            logger.info("No new/changed openings to alert on; skipping.")
            result["reason"] = "nothing-to-report"
            return result

        subject, body = composed
        if config.email.active:
            result["email"] = send_email(
                config.email, subject, body, compose_html(scan_result, config.triggers)
            )
        if config.slack.active:
            result["slack"] = send_slack(config.slack, f"*{subject}*\n{body}")
        return result
    except Exception:  # noqa: BLE001 - defensive; alerts must never raise
        logger.exception("Unexpected error while sending alerts")
        result["reason"] = "error"
        return result
