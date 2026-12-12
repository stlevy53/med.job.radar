"""CLI entry point: run one Med Job Radar scan.

Usage examples (from the repo root, with the venv active)::

    python scripts/run_scan.py
    python scripts/run_scan.py --sources public_safety_testing,neogov
    python scripts/run_scan.py --force-refresh --no-mark-closed
    python scripts/run_scan.py --quiet

Exits 0 on success (even when individual scrapers fail — those are reported in
the summary), non-zero only on an unexpected fatal error.
"""

from __future__ import annotations

import argparse
import os
import logging
import sys
from pathlib import Path

# Make the repo root importable when run as a script.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from radar.pipeline import run_scan  # noqa: E402


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run one Med Job Radar scan.")
    parser.add_argument(
        "--force-refresh",
        action="store_true",
        help="Bypass scraper HTTP caches and refetch every source.",
    )
    parser.add_argument(
        "--sources",
        default=None,
        help="Comma-separated scraper names to run (default: all registered).",
    )
    parser.add_argument(
        "--skip-sources",
        default=os.environ.get("RADAR_SKIP_SOURCES", ""),
        help="Comma-separated scraper names to skip (env: RADAR_SKIP_SOURCES). "
        "CI uses this to keep quota-limited APIs out of push-triggered runs.",
    )
    parser.add_argument(
        "--report-filtered",
        action="store_true",
        help="Print titles the role filter dropped, with counts.",
    )
    parser.add_argument(
        "--mark-closed",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Mark openings not seen this run as closed (default: on). "
        "Use --no-mark-closed to disable.",
    )
    parser.add_argument(
        "--no-alerts",
        dest="send_alerts",
        action="store_false",
        default=True,
        help="Do not dispatch email/Slack alerts for this run.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Only print the final summary (WARNING+ logging).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    sources = (
        [s.strip() for s in args.sources.split(",") if s.strip()]
        if args.sources
        else None
    )
    skip = {s.strip() for s in args.skip_sources.split(",") if s.strip()}
    if skip:
        import radar.scrapers  # noqa: F401  (registers sources)
        from radar.scrapers.base import get_scraper_classes

        sources = [n for n in (sources or sorted(get_scraper_classes())) if n not in skip]
        print(f"Skipping sources this run: {', '.join(sorted(skip))}")

    result = run_scan(
        sources=sources,
        force_refresh=args.force_refresh,
        mark_closed=args.mark_closed,
        send_alerts=args.send_alerts,
    )

    print("\n=== Med Job Radar scan summary ===")
    print(result.summary_line())
    if result.scraper_counts:
        print("\nPer-source counts:")
        for name, count in sorted(result.scraper_counts.items()):
            print(f"  {name}: {count}")
    if result.out_of_scope_places:
        print("\nDropped as outside King/Snohomish (top 10; add real in-area cities to radar/locations.py):")
        for place, count in result.out_of_scope_places.most_common(10):
            print(f"  {place}: {count}")
    if args.report_filtered:
        from radar.scrapers._common import FILTERED_TITLES

        print(f"\nFiltered out by role ({sum(FILTERED_TITLES.values())}, top 60):")
        for (title, reason), count in FILTERED_TITLES.most_common(60):
            print(f"  {count:>3}  {title}  [{reason}]")
    if result.scraper_errors:
        print("\nScraper errors:")
        for name, err in sorted(result.scraper_errors.items()):
            print(f"  {name}: {err}")
    if result.new_openings:
        print(f"\nNEW ({result.total_new}):")
        for op in result.new_openings:
            print(f"  + {op.get('employer_name')} — {op.get('position_title')}")
    if result.changed_openings:
        print(f"\nCHANGED ({result.total_changed}):")
        for ch in result.changed_openings:
            fields = ", ".join(ch.changed_fields.keys())
            print(
                f"  ~ {ch.opening.get('employer_name')} — "
                f"{ch.opening.get('position_title')} ({fields})"
            )
    if result.closed_openings:
        print(f"\nCLOSED ({result.total_closed}):")
        for op in result.closed_openings:
            print(f"  - {op.get('employer_name')} — {op.get('position_title')}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
