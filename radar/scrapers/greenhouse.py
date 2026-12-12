"""Greenhouse job boards (public JSON API, no key).

Endpoint: ``https://boards-api.greenhouse.io/v1/boards/{token}/jobs``
One request per employer returns the employer's whole board, so this is a
complete listing (postings missing from a successful scrape are closed).
"""

from __future__ import annotations

import logging
import re
from typing import Any

from ..employers import employers_for_ats
from ._common import make_opening, pick_location
from ._parsing import parse_city_state
from .base import BaseScraper, register_scraper

logger = logging.getLogger(__name__)

API = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs"


def _locations(name: str) -> list[tuple[Any, Any]]:
    parts = [p for p in re.split(r"\s*(?:;|\||/| or )\s*", name or "") if p.strip()]
    return [parse_city_state(p) for p in parts] or [(None, None)]


@register_scraper
class GreenhouseScraper(BaseScraper):
    name = "greenhouse"

    def scrape(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for emp in employers_for_ats("greenhouse"):
            data = self.fetch_json(API.format(token=emp.ats_id))
            for job in data.get("jobs") or []:
                city, state = pick_location(_locations((job.get("location") or {}).get("name", "")))
                op = make_opening(
                    source=self.name,
                    url=job.get("absolute_url"),
                    employer=emp.name,
                    title=job.get("title", ""),
                    city=city,
                    state=state,
                    date_posted=job.get("first_published") or job.get("updated_at"),
                    raw={"id": job.get("id"), "location": job.get("location")},
                )
                if op:
                    out.append(op)
            logger.info("greenhouse/%s: %d board jobs", emp.ats_id, len(data.get("jobs") or []))
        return out
