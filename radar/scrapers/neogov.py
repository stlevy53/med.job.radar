"""NEOGOV / GovernmentJobs.com site-wide search (public, no key).

GovernmentJobs hosts most public employers here: King and Snohomish
counties, cities, health districts, and public hospital districts
(EvergreenHealth, Valley Medical). Searching the whole site by keyword and
county catches all of them in a few requests, instead of one agency at a time.

The site renders its results in the browser; this calls the same list
endpoint the page loads (``/jobs`` with ``X-Requested-With``), which returns
an HTML fragment (sometimes wrapped in JSON) of ``li.job-item`` entries.
Partial listing: keyword matches only, capped pages.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional
from urllib.parse import urljoin

from ._common import make_opening, search_areas
from ._parsing import clean_text, make_soup
from .base import BaseScraper, register_scraper

logger = logging.getLogger(__name__)

GJ_BASE = "https://www.governmentjobs.com"
SEARCH_URL = f"{GJ_BASE}/jobs"

#: One word per track keeps requests low; the title gate does the rest.
KEYWORDS = ("EMT", "phlebotomist", "medical assistant")
MAX_PAGES = 3


def unwrap(text: str) -> str:
    """Return the HTML fragment whether the endpoint sent HTML or JSON."""

    t = (text or "").lstrip()
    if not t.startswith("{"):
        return text
    try:
        data = json.loads(t)
    except ValueError:
        return text
    # Observed shape (2026-12-12): {"success", "view1": <results HTML>,
    # "view2": <filters HTML>, ..., "jobCount"}.
    for key in ("view1", "html", "Html", "view", "View", "data", "result"):
        if isinstance(data.get(key), str):
            return data[key]
    return max((v for v in data.values() if isinstance(v, str)), key=len, default="")


def parse_results(html: str) -> list[dict[str, Optional[str]]]:
    """Return ``[{title, url, org, location}]`` from a results fragment."""

    soup = make_soup(unwrap(html))
    out: list[dict[str, Optional[str]]] = []
    items = soup.select("li.job-item")
    if items:
        for item in items:
            a = item.select_one("a.job-details-link, a.item-details-link")
            if not a:
                continue
            org = item.select_one(".job-organization")
            loc = item.select_one(".job-location")
            out.append({
                "title": clean_text(a.get_text()),
                "url": urljoin(GJ_BASE, a.get("href") or ""),
                "org": clean_text(org.get_text()) if org else None,
                "location": clean_text(loc.get_text()) if loc else None,
            })
        return out
    for a in soup.select("a.job-details-link, a.item-details-link"):
        out.append({"title": clean_text(a.get_text()), "url": urljoin(GJ_BASE, a.get("href") or ""),
                    "org": None, "location": None})
    return out


@register_scraper
class NeogovScraper(BaseScraper):
    name = "neogov"
    complete_listing = False

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("rate_limit", 5.0)
        kwargs.setdefault("max_attempts", 2)
        kwargs.setdefault("timeout", 20)
        super().__init__(*args, **kwargs)

    def scrape(self) -> list[dict[str, Any]]:
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for area in search_areas():
            location = area.location
            for kw in KEYWORDS:
                for page in range(1, MAX_PAGES + 1):
                    html = self.fetch_text(
                        SEARCH_URL,
                        params={"keyword": kw, "location": location, "distance": area.radius_miles,
                                "isFiltered": "true", "page": page},
                        headers={"X-Requested-With": "XMLHttpRequest",
                                 "Accept": "application/json, text/html, */*"},
                    )
                    rows = parse_results(html)
                    new = [r for r in rows if r["url"] and r["url"] not in seen]
                    for r in new:
                        seen.add(r["url"])
                        op = make_opening(
                            source=self.name,
                            url=r["url"],
                            employer=r["org"] or "",
                            title=r["title"] or "",
                            location=r["location"],
                            raw={"search_location": location},
                        )
                        if op:
                            out.append(op)
                    if len(rows) < 10 or not new:
                        break
        return out
