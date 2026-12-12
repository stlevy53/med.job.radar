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
    host = _config.env("SMTP_HOST", email_yaml.get("smtp_host"))
    port_raw = _config.env("SMTP_PORT")
    port = int(port_raw) if port_raw else int(email_yaml.get("smtp_port", 587) or 587)
    use_tls = (
        _config.env_bool("SMTP_USE_TLS", True)
        if _config.env("SMTP_USE_TLS") is not None
        else bool(email_yaml.get("use_tls", True))
    )
    username = _config.env("SMTP_USERNAME", email_yaml.get("username"))
    password = _config.env("SMTP_PASSWORD", email_yaml.get("password"))
    from_addr = _config.env("ALERT_FROM", email_yaml.get("from_addr"))
    to_addrs = _split_addrs(_config.env("ALERT_TO")) or _split_addrs(
        email_yaml.get("to_addrs")
    )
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
        "on_status_open": bool(triggers_yaml.get("on_status_open", True)),
        "on_deadline_change": bool(triggers_yaml.get("on_deadline_change", True)),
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


def compose_message(
    scan_result: "ScanResult", triggers: Optional[dict[str, bool]] = None
) -> Optional[tuple[str, str]]:
    """Return ``(subject, body)`` summarizing the scan, or ``None`` if nothing.

    Honors the trigger toggles: new openings are included when
    ``on_new_opening`` is set; changed openings are included only for their
    status/deadline changes per ``on_status_open`` / ``on_deadline_change``.
    """

    triggers = triggers or {}
    new_openings = list(getattr(scan_result, "new_openings", []) or [])
    if not triggers.get("on_new_opening", True):
        new_openings = []

    changed_pairs: list[tuple[Any, dict[str, tuple[Any, Any]]]] = []
    for changed in getattr(scan_result, "changed_openings", []) or []:
        relevant = _relevant_changes(changed, triggers)
        if relevant:
            changed_pairs.append((changed, relevant))

    if not new_openings and not changed_pairs:
        return None

    subject = f"Med Job Radar: {len(new_openings)} new, {len(changed_pairs)} changed"

    lines: list[str] = []
    if new_openings:
        lines.append(f"NEW OPENINGS ({len(new_openings)})")
        lines.append("-" * 40)
        for op in new_openings:
            lines.append(
                f"- {op.get('employer_name', '?')} — "
                f"{op.get('position_title', '?')} "
                f"[{op.get('role_type', '?')}/{op.get('status', '?')}]"
            )
            loc = ", ".join(
                p for p in (op.get("city"), op.get("county")) if p
            )
            if loc:
                lines.append(f"    {loc}")
            lines.append(f"    {_fmt_deadline(op)}")
            if op.get("source_url"):
                lines.append(f"    {op['source_url']}")
        lines.append("")

    if changed_pairs:
        lines.append(f"CHANGED OPENINGS ({len(changed_pairs)})")
        lines.append("-" * 40)
        for changed, relevant in changed_pairs:
            op = getattr(changed, "opening", {}) or {}
            lines.append(
                f"- {op.get('employer_name', '?')} — "
                f"{op.get('position_title', '?')}"
            )
            for name, (old, new) in relevant.items():
                lines.append(f"    {name}: {old} -> {new}")
            if op.get("source_url"):
                lines.append(f"    {op['source_url']}")
        lines.append("")

    return subject, "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------- #
# Channels
# --------------------------------------------------------------------------- #
def send_email(cfg: EmailConfig, subject: str, body: str) -> bool:
    """Send ``body`` via SMTP. Returns ``True`` on success, ``False`` otherwise.

    Never raises; SMTP failures are logged and reported as ``False``.
    """

    if not cfg.active:
        return False
    try:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = cfg.from_addr or (cfg.username or "fd-app-radar@localhost")
        msg["To"] = ", ".join(cfg.to_addrs)
        msg.set_content(body)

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
            result["email"] = send_email(config.email, subject, body)
        if config.slack.active:
            result["slack"] = send_slack(config.slack, f"*{subject}*\n{body}")
        return result
    except Exception:  # noqa: BLE001 - defensive; alerts must never raise
        logger.exception("Unexpected error while sending alerts")
        result["reason"] = "error"
        return result
