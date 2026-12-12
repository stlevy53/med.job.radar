"""Pre-filtered "Search on Indeed" links for the dashboard.

These are plain links a person clicks; nothing here fetches indeed.com.
Searches come from ``indeed_searches`` in employers.yaml, one link per search
per search area (``search_areas``). Indeed filters by city + radius, not
county, so results can include Pierce and Kitsap jobs; the dashboard says so.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from .employers import load_config

__all__ = ["indeed_searches", "indeed_url"]

BASE = "https://www.indeed.com/jobs"


def indeed_url(query: str, location: str, radius_miles: int, days: int) -> str:
    return BASE + "?" + urlencode({
        "q": query,
        "l": location,
        "radius": radius_miles,
        "fromage": days,
        "sort": "date",
    })


def indeed_searches() -> list[dict[str, Any]]:
    """Return ``[{label, area, track, url}]`` for the dashboard buttons."""

    cfg = load_config()
    block = cfg.get("indeed_searches") or {}
    days = int(block.get("posted_within_days", 14))
    areas = cfg.get("search_areas") or []
    out: list[dict[str, Any]] = []
    for s in block.get("searches") or []:
        for a in areas:
            out.append({
                "label": s["label"],
                "track": s.get("track"),
                "area": a["name"],
                "url": indeed_url(s["query"], a["location"], int(a.get("radius_miles", 25)), days),
            })
    return out
