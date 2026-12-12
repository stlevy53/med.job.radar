"""Helpers shared by the Phase 2 source adapters."""

from __future__ import annotations

import logging
import os
from collections import Counter
from datetime import date, datetime, timezone
from typing import Any, Iterable, Optional

from ..employers import load_config
from ..locations import in_scope
from ..models import NormalizedOpening
from ..roles import classify
from ._parsing import classify_role_type, parse_city_state, parse_date, tidy_title

logger = logging.getLogger(__name__)

#: (title, reason) -> count of postings the role filter dropped this process.
#: run_scan --report-filtered prints it; Phase 3 labeling uses it.
FILTERED_TITLES: Counter = Counter()

__all__ = [
    "FILTERED_TITLES",
    "source_disabled",
    "SearchArea",
    "search_areas",
    "env",
    "pick_location",
    "to_date",
    "make_opening",
]


class SearchArea(dict):
    """``{"name", "location", "radius_miles"}`` from employers.yaml."""

    @property
    def location(self) -> str:
        return self["location"]

    @property
    def radius_miles(self) -> int:
        return int(self.get("radius_miles", 25))

    @property
    def radius_km(self) -> int:
        return round(self.radius_miles * 1.609)


def search_areas() -> list[SearchArea]:
    """Search centers for keyword APIs. The scope gate trims the overspill."""

    raw = load_config().get("search_areas") or [
        {"name": "Seattle", "location": "Seattle, WA", "radius_miles": 25}
    ]
    return [SearchArea(a) for a in raw]


def source_disabled(name: str) -> Optional[str]:
    """Return the reason a source is switched off in employers.yaml, or None.

    Set ``RADAR_ENABLE_ALL_SOURCES=1`` to ignore the list (probe runs).
    """

    if os.environ.get("RADAR_ENABLE_ALL_SOURCES") == "1":
        return None
    reason = (load_config().get("disabled_sources") or {}).get(name)
    return str(reason) if reason else None


def env(*names: str) -> Optional[dict[str, str]]:
    """Return ``{name: value}`` if every env var is set and non-blank, else ``None``.

    Keyed sources call this and return ``[]`` (a clean, successful empty
    scrape) when their keys are missing, so CI stays green before the
    repository secrets are added.
    """

    values = {n: (os.environ.get(n) or "").strip() for n in names}
    if all(values.values()):
        return values
    return None


def pick_location(
    candidates: Iterable[tuple[Optional[str], Optional[str]]],
) -> tuple[Optional[str], Optional[str]]:
    """Choose one (city, state) for a posting listed at several places.

    Prefers the first in-scope (King/Snohomish) location so a multi-site
    posting that includes Everett is not dropped for also listing Tacoma.
    """

    cands = [(c, s) for c, s in candidates if c or s]
    for city, state in cands:
        if in_scope(city, None, state or "WA"):
            return city, state
    return cands[0] if cands else (None, None)


def to_date(value: Any) -> Optional[date]:
    """Parse ISO strings, ISO datetimes, epoch seconds/ms, or ``date`` objects."""

    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)):
        secs = value / 1000 if value > 10_000_000_000 else value
        return datetime.fromtimestamp(secs, tz=timezone.utc).date()
    return parse_date(str(value)[:10]) or parse_date(str(value))


def make_opening(
    *,
    source: str,
    url: str,
    employer: str,
    title: str,
    location: Optional[str] = None,
    city: Optional[str] = None,
    state: Optional[str] = None,
    county: Optional[str] = None,
    schedule: Optional[str] = None,
    date_posted: Any = None,
    deadline: Any = None,
    raw: Optional[dict[str, Any]] = None,
) -> Optional[dict[str, Any]]:
    """Build a normalized opening dict, or ``None`` if the title is off-track.

    ``location`` is a free-text "City, ST" string used when ``city``/``state``
    are not given separately.
    """

    title = tidy_title(title)
    role = classify(title, employer)
    if not role.shown:
        if title:
            FILTERED_TITLES[(title, role.excluded or "no track match")] += 1
        return None
    tracks = list(role.tracks)
    if not url or not employer:
        return None
    if location and not (city or state):
        city, state = parse_city_state(location)
    opening = NormalizedOpening(
        source=source,
        source_url=url,
        employer_name=employer,
        position_title=title,
        city=city or None,
        county=county or None,
        state=state or "WA",
        role_type=classify_role_type(title, schedule),
        date_posted=to_date(date_posted),
        application_deadline=to_date(deadline),
        raw={"tracks": tracks, "credential": role.credential, **(raw or {})},
    )
    return opening.to_dict()
