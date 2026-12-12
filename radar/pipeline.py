"""Scan orchestration for Med Job Radar.

:func:`run_scan` ties the whole system together for one scan run:

    scrape (all sources, isolated) -> King/Snohomish scope gate
    -> normalize + dedupe -> upsert -> diff -> mark-closed (optional) -> alerts

It is deliberately importable and side-effect-free: heavy collaborators
(:mod:`radar.normalize` and the concrete scrapers) are imported lazily *inside*
:func:`run_scan` so this module loads even while those are still being built,
and tests can inject fakes via the ``scrapers`` / ``normalize_fn`` parameters.

The run returns a :class:`ScanResult` — counts plus the NEW / CHANGED / CLOSED
lists — which both the CLI and the alerts layer consume.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta
from datetime import datetime, timezone
from typing import Any, Callable, Optional, Sequence

from .db import get_session, init_db, upsert_opening
from .locations import county_for_city, in_scope, normalize_city
from .models import Opening

logger = logging.getLogger("radar.pipeline")

#: Type of a normalize function: list[dict] -> list[dict].
NormalizeFn = Callable[[list[dict[str, Any]]], list[dict[str, Any]]]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# --------------------------------------------------------------------------- #
# Result shapes
# --------------------------------------------------------------------------- #
@dataclass
class ChangedOpening:
    """A meaningfully-changed opening plus what changed.

    ``opening`` is a plain dict snapshot (``Opening.to_dict()``); ``changed_fields``
    maps ``field -> (old_value, new_value)``.
    """

    uid: str
    opening: dict[str, Any]
    changed_fields: dict[str, tuple[Any, Any]] = field(default_factory=dict)


@dataclass
class ScanResult:
    """Structured outcome of a single :func:`run_scan`.

    Attributes:
        started_at / finished_at: Run timestamps (UTC, naive).
        scraper_counts: ``source -> number of raw dicts returned``.
        scraper_errors: ``source -> error string`` for scrapers that failed.
        total_scraped: Raw dicts collected across all scrapers.
        total_out_of_scope: Raw dicts dropped by the King/Snohomish gate.
        out_of_scope_places: ``"city, county, state" -> count`` for the drops,
            so unrecognized in-area cities can be added to the city table.
        total_normalized: Dicts remaining after normalize + dedupe.
        new_openings: Dict snapshots of openings first seen this run.
        changed_openings: :class:`ChangedOpening` entries for meaningful changes.
        closed_openings: Dict snapshots of openings marked closed this run.
        unchanged_count: Re-seen openings with no meaningful change.
    """

    started_at: datetime = field(default_factory=_utcnow)
    finished_at: Optional[datetime] = None
    scraper_counts: dict[str, int] = field(default_factory=dict)
    scraper_errors: dict[str, str] = field(default_factory=dict)
    total_scraped: int = 0
    total_out_of_scope: int = 0
    out_of_scope_places: Counter = field(default_factory=Counter)
    total_normalized: int = 0
    new_openings: list[dict[str, Any]] = field(default_factory=list)
    changed_openings: list[ChangedOpening] = field(default_factory=list)
    closed_openings: list[dict[str, Any]] = field(default_factory=list)
    unchanged_count: int = 0

    @property
    def total_new(self) -> int:
        return len(self.new_openings)

    @property
    def total_changed(self) -> int:
        return len(self.changed_openings)

    @property
    def total_closed(self) -> int:
        return len(self.closed_openings)

    @property
    def has_updates(self) -> bool:
        """True when there's something worth alerting on."""

        return bool(self.new_openings or self.changed_openings)

    def summary_line(self) -> str:
        """One-line human summary for CLI/log output."""

        return (
            f"scraped={self.total_scraped} "
            f"out_of_scope={self.total_out_of_scope} "
            f"normalized={self.total_normalized} "
            f"new={self.total_new} changed={self.total_changed} "
            f"closed={self.total_closed} unchanged={self.unchanged_count}"
        )


# --------------------------------------------------------------------------- #
# Scraper collection (isolated per source)
# --------------------------------------------------------------------------- #
def _collect_scrapers(
    sources: Optional[Sequence[str]],
    scraper_opts: dict[str, Any],
    injected: Optional[Sequence[Any]],
) -> list[Any]:
    """Return the scraper instances to run, honoring an optional name filter."""

    if injected is not None:
        scrapers = list(injected)
    else:
        # Lazy import so this module stays importable before scrapers land,
        # and so importing the package triggers registry population.
        import radar.scrapers  # noqa: F401  (import side effect: registration)
        from radar.scrapers.base import get_scrapers

        scrapers = get_scrapers(**scraper_opts)

    if sources is not None:  # an empty list means "run nothing", not "run all"
        wanted = {s.strip() for s in sources if s.strip()}
        scrapers = [s for s in scrapers if getattr(s, "name", None) in wanted]
        missing = wanted - {getattr(s, "name", None) for s in scrapers}
        if missing:
            logger.warning("Requested unknown source(s): %s", ", ".join(sorted(missing)))
    return scrapers


#: A posting from a partial-listing source (keyword-search APIs that return
#: only the top N matches) is marked closed after this many days unseen.
PARTIAL_SOURCE_STALE_DAYS = 14


def _run_scrapers(
    scrapers: Sequence[Any], result: ScanResult
) -> tuple[list[dict[str, Any]], set[str]]:
    """Run each scraper in isolation; return (all raw dicts, succeeded sources).

    A scraper that raises is logged and skipped — one bad source never aborts
    the scan — and its source is *not* included in ``succeeded`` so we won't
    wrongly mark that source's openings closed.
    """

    raw: list[dict[str, Any]] = []
    succeeded: set[str] = set()
    for scraper in scrapers:
        name = getattr(scraper, "name", scraper.__class__.__name__)
        try:
            items = list(scraper.scrape() or [])
            raw.extend(items)
            result.scraper_counts[name] = len(items)
            succeeded.add(name)
            logger.info("Scraper %s returned %d openings", name, len(items))
        except Exception as exc:  # noqa: BLE001 - isolate per-source failures
            result.scraper_errors[name] = f"{type(exc).__name__}: {exc}"
            logger.exception("Scraper %s failed", name)
    return raw, succeeded


# --------------------------------------------------------------------------- #
# Main entry point
# --------------------------------------------------------------------------- #
def _apply_scope(raw: list[dict[str, Any]], result: ScanResult) -> list[dict[str, Any]]:
    """Keep only King/Snohomish postings and backfill a missing county.

    Runs before normalize so dedupe never merges an in-area posting with an
    out-of-area copy. Drops are tallied on ``result`` (never silently lost).
    """

    kept: list[dict[str, Any]] = []
    for item in raw:
        city, county, state = item.get("city"), item.get("county"), item.get("state")
        if in_scope(city, county, state or "WA"):
            if not county:
                item["county"] = county_for_city(city)
            item["city"] = normalize_city(city, item.get("county"))
            kept.append(item)
        else:
            result.total_out_of_scope += 1
            place = ", ".join(str(x) for x in (city, county, state) if x) or "(no location)"
            result.out_of_scope_places[place] += 1
    if result.total_out_of_scope:
        logger.info("Scope gate dropped %d posting(s) outside King/Snohomish", result.total_out_of_scope)
    return kept


def run_scan(
    sources: Optional[Sequence[str]] = None,
    force_refresh: bool = False,
    mark_closed: bool = True,
    send_alerts: bool = True,
    config: Optional[Any] = None,
    scrapers: Optional[Sequence[Any]] = None,
    normalize_fn: Optional[NormalizeFn] = None,
) -> ScanResult:
    """Run one full scan and return a :class:`ScanResult`.

    Args:
        sources: Optional list of scraper ``name``s to restrict the run to.
        force_refresh: Bypass scraper HTTP caches (passed to each scraper).
        mark_closed: If ``True`` (default), openings from successfully-scanned
            sources that were NOT seen this run are marked ``status="closed"``.
        send_alerts: If ``True`` (default), dispatch alerts for the diff after
            committing. Alerts no-op when unconfigured.
        config: Optional pre-loaded :class:`radar.alerts.AlertConfig` (loaded
            lazily otherwise).
        scrapers: Optional explicit scraper instances (test injection). When
            given, the registry is not consulted.
        normalize_fn: Optional normalize callable (test injection). Defaults to
            :func:`radar.normalize.normalize_and_dedupe`, imported lazily.

    Returns:
        A :class:`ScanResult` with counts and NEW/CHANGED/CLOSED lists.
    """

    result = ScanResult()
    logger.info("Starting scan (sources=%s, force_refresh=%s)", sources, force_refresh)

    init_db()

    scraper_opts: dict[str, Any] = {"force_refresh": force_refresh}
    scraper_list = _collect_scrapers(sources, scraper_opts, scrapers)

    raw, succeeded_sources = _run_scrapers(scraper_list, result)
    result.total_scraped = len(raw)
    raw = _apply_scope(raw, result)

    # Normalize + dedupe (lazy import keeps this module load-safe).
    if normalize_fn is None:
        from radar.normalize import normalize_and_dedupe as normalize_fn  # type: ignore

    normalized = list(normalize_fn(raw) or [])
    result.total_normalized = len(normalized)

    session = get_session()
    try:
        run_started = _utcnow()

        for item in normalized:
            upsert = upsert_opening(session, item)
            if upsert.is_new:
                result.new_openings.append(_snapshot(upsert.opening))
            elif upsert.is_changed:
                result.changed_openings.append(
                    ChangedOpening(
                        uid=upsert.uid,
                        opening=_snapshot(upsert.opening),
                        changed_fields=dict(upsert.changed_fields),
                    )
                )
            else:
                result.unchanged_count += 1

        session.commit()

        if mark_closed and succeeded_sources:
            partial = {
                getattr(s, "name", "") for s in scraper_list
                if not getattr(s, "complete_listing", True)
            }
            _mark_closed(session, succeeded_sources - partial, run_started, result)
            if succeeded_sources & partial:
                _mark_closed(
                    session,
                    succeeded_sources & partial,
                    run_started - timedelta(days=PARTIAL_SOURCE_STALE_DAYS),
                    result,
                )
            session.commit()
    finally:
        session.close()

    result.finished_at = _utcnow()
    logger.info("Scan complete: %s", result.summary_line())

    if send_alerts:
        _dispatch_alerts(result, config)

    return result


def _snapshot(opening: Optional[Opening]) -> dict[str, Any]:
    """Return a plain-dict snapshot of an ORM row (safe after commit)."""

    if opening is None:
        return {}
    return opening.to_dict()


def _mark_closed(
    session: Any,
    succeeded_sources: set[str],
    run_started: datetime,
    result: ScanResult,
) -> None:
    """Mark openings last seen before ``run_started`` as ``closed``.

    Only sources that scraped successfully are considered, so a failed source
    never causes its openings to be closed en masse. Already-closed rows are
    left untouched. For partial-listing sources the caller passes a cutoff
    :data:`PARTIAL_SOURCE_STALE_DAYS` earlier than the run start.
    """

    from .models import Status

    if not succeeded_sources:
        return

    stale = (
        session.query(Opening)
        .filter(
            Opening.source.in_(succeeded_sources),
            Opening.last_seen < run_started,
            Opening.status != Status.CLOSED.value,
        )
        .all()
    )
    now = _utcnow()
    for row in stale:
        row.status = Status.CLOSED.value
        row.last_changed = now
        result.closed_openings.append(_snapshot(row))
    if stale:
        logger.info("Marked %d opening(s) closed (not seen this run)", len(stale))


def _dispatch_alerts(result: ScanResult, config: Optional[Any]) -> None:
    """Send alerts for the diff; never let alerting break the scan."""

    try:
        from . import alerts

        alerts.send_alerts(result, config)
    except Exception:  # noqa: BLE001 - defensive belt-and-suspenders
        logger.exception("Alert dispatch failed")
