"""USAJobs official Search API (free key; federal jobs, e.g. VA Puget Sound).

Docs: https://developer.usajobs.gov. Requires ``USAJOBS_API_KEY`` and
``USAJOBS_USER_AGENT`` (the email registered for the key); skipped cleanly
when either is missing. Keyword search returns matches only, so this is a
partial listing.
"""

from __future__ import annotations

import logging
from typing import Any

from ..employers import search_keywords
from ._common import env, make_opening, pick_location, search_areas
from ._parsing import parse_city_state
from .base import BaseScraper, register_scraper

logger = logging.getLogger(__name__)

API = "https://data.usajobs.gov/api/Search"


@register_scraper
class USAJobsScraper(BaseScraper):
    name = "usajobs"
    complete_listing = False
    official_api = True

    def scrape(self) -> list[dict[str, Any]]:
        keys = env("USAJOBS_API_KEY", "USAJOBS_USER_AGENT")
        if not keys:
            logger.info("usajobs: USAJOBS_API_KEY / USAJOBS_USER_AGENT not set; skipping")
            return []
        headers = {
            "Host": "data.usajobs.gov",
            "User-Agent": keys["USAJOBS_USER_AGENT"],
            "Authorization-Key": keys["USAJOBS_API_KEY"],
        }
        keywords = sorted({k for ks in search_keywords().values() for k in ks})
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for area in search_areas():
            for kw in keywords:
                data = self.fetch_json(
                    API,
                    params={
                        "Keyword": kw,
                        "LocationName": area.location,
                        "Radius": area.radius_miles,
                        "ResultsPerPage": 100,
                    },
                    headers=headers,
                )
                sr = data.get("SearchResult") or {}
                items = sr.get("SearchResultItems") or []
                logger.info(
                    "usajobs: %r near %s -> %s total, titles: %s",
                    kw, area.location, sr.get("SearchResultCountAll"),
                    [(i.get("MatchedObjectDescriptor") or {}).get("PositionTitle") for i in items[:5]],
                )
                for item in items:
                    d = item.get("MatchedObjectDescriptor") or {}
                    url = d.get("PositionURI")
                    if not url or url in seen:
                        continue
                    seen.add(url)
                    city, state = pick_location(
                        parse_city_state(loc.get("CityName") or loc.get("LocationName"))
                        for loc in d.get("PositionLocation") or []
                    )
                    schedule = " ".join(s.get("Name", "") for s in d.get("PositionSchedule") or [])
                    op = make_opening(
                        source=self.name,
                        url=url,
                        employer=d.get("OrganizationName") or d.get("DepartmentName") or "",
                        title=d.get("PositionTitle", ""),
                        city=city,
                        state=state,
                        schedule=schedule,
                        date_posted=d.get("PublicationStartDate"),
                        deadline=d.get("ApplicationCloseDate"),
                        raw={
                            "position_id": d.get("PositionID"),
                            "pay": d.get("PositionRemuneration"),
                        },
                    )
                    if op:
                        out.append(op)
        return out
