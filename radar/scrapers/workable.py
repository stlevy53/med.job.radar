"""Workable job boards (public widget JSON, no key).

Endpoint: ``https://apply.workable.com/api/v1/widget/accounts/{slug}``
Returns the account's whole board, so this is a complete listing.
"""

from __future__ import annotations

import logging
from typing import Any

from ..employers import employers_for_ats
from ._common import make_opening, pick_location
from ._parsing import parse_city_state
from .base import BaseScraper, register_scraper

logger = logging.getLogger(__name__)

API = "https://apply.workable.com/api/v1/widget/accounts/{slug}"


def _state(value: Any) -> Any:
    if not value:
        return None
    return parse_city_state(f"x, {value}")[1]


@register_scraper
class WorkableScraper(BaseScraper):
    name = "workable"

    def scrape(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for emp in employers_for_ats("workable"):
            data = self.fetch_json(API.format(slug=emp.ats_id))
            jobs = data.get("jobs") or []
            # The widget lists a multi-site job once per site; merge by URL so
            # one posting yields one row, placed at its in-area site if any.
            by_url: dict[str, list[dict[str, Any]]] = {}
            for job in jobs:
                by_url.setdefault(job.get("url") or job.get("shortlink") or "", []).append(job)
            for group in by_url.values():
                job = group[0]
                cands = [(j.get("city"), _state(j.get("state"))) for j in group]
                cands += [
                    (loc.get("city"), _state(loc.get("region")))
                    for loc in job.get("locations") or []
                    if not loc.get("hidden")
                ]
                city, state = pick_location(cands)
                op = make_opening(
                    source=self.name,
                    url=job.get("url") or job.get("shortlink"),
                    employer=emp.name,
                    title=job.get("title", ""),
                    city=city,
                    state=state,
                    schedule=job.get("employment_type"),
                    date_posted=job.get("published_on") or job.get("created_at"),
                    raw={"shortcode": job.get("shortcode"), "department": job.get("department")},
                )
                if op:
                    out.append(op)
            logger.info("workable/%s: %d board jobs", emp.ats_id, len(jobs))
        return out
