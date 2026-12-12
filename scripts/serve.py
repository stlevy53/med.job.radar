"""CLI entry point: serve the Med Job Radar dashboard.

Usage examples (from the repo root, with the venv active)::

    python scripts/serve.py
    python scripts/serve.py --host 0.0.0.0 --port 8080
    python scripts/serve.py --with-scheduler

With ``--with-scheduler`` an in-process APScheduler runs ``run_scan`` on the
interval configured in ``config/settings.yaml`` (``schedule.interval_minutes``
or ``schedule.cron``). The plain serve path stays simple and does no scanning.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

# Make the repo root importable when run as a script.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from radar.config import load_settings  # noqa: E402
from radar.web import create_app  # noqa: E402

logger = logging.getLogger("radar.serve")


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Serve the Med Job Radar dashboard.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default 127.0.0.1).")
    parser.add_argument("--port", type=int, default=5000, help="Bind port (default 5000).")
    parser.add_argument("--debug", action="store_true", help="Run Flask in debug mode.")
    parser.add_argument(
        "--with-scheduler",
        action="store_true",
        help="Also run periodic scans in-process (interval from settings.yaml).",
    )
    return parser.parse_args(argv)


def _start_scheduler() -> object | None:
    """Start a background APScheduler running run_scan on the configured cadence.

    Returns the scheduler (so it stays referenced) or ``None`` if scheduling is
    disabled/misconfigured. Never fatal — a scheduling problem shouldn't stop
    the dashboard from serving.
    """

    try:
        from apscheduler.schedulers.background import BackgroundScheduler
        from apscheduler.triggers.cron import CronTrigger
        from apscheduler.triggers.interval import IntervalTrigger

        from radar.pipeline import run_scan
    except Exception:  # noqa: BLE001
        logger.exception("Could not import scheduler dependencies; scans disabled")
        return None

    schedule = (load_settings().get("schedule") or {})
    interval_minutes = schedule.get("interval_minutes")
    cron = schedule.get("cron")

    if interval_minutes:
        trigger = IntervalTrigger(minutes=int(interval_minutes))
        desc = f"every {interval_minutes} min"
    elif cron:
        trigger = CronTrigger.from_crontab(cron)
        desc = f"cron '{cron}'"
    else:
        logger.warning("No schedule.interval_minutes or schedule.cron set; scans off")
        return None

    scheduler = BackgroundScheduler(daemon=True)
    scheduler.add_job(run_scan, trigger, id="scan", replace_existing=True)
    scheduler.start()
    logger.info("Background scanner started (%s)", desc)
    return scheduler


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    scheduler = None
    if args.with_scheduler:
        scheduler = _start_scheduler()

    app = create_app()
    try:
        app.run(host=args.host, port=args.port, debug=args.debug, use_reloader=False)
    finally:
        if scheduler is not None:
            scheduler.shutdown(wait=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
