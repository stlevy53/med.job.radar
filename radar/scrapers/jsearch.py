"""JSearch (OpenWeb Ninja): Google for Jobs results, including Indeed listings.

This is how Indeed postings reach the dashboard without touching indeed.com.
Requires ``JSEARCH_API_KEY`` (an OpenWeb Ninja key, sent as ``x-api-key``);
skipped cleanly when missing. RapidAPI keys use different headers and are not
supported. Partial listing (10 newest matches per query).

Call budget: one call per query per search area (3 x 2 = 6/day, ~180/month),
inside the free tier's 200 requests/month. Push runs skip this source, so
the budget goes to the daily scan.
"""

from __future__ import annotations

import logging
from typing import Any

from ._common import env, make_opening, search_areas
from .base import BaseScraper, register_scraper

logger = logging.getLogger(__name__)

API = "https://api.openwebninja.com/jsearch/search-v2"

#: One natural-language query per track; the location is appended per area.
TRACK_QUERIES = {
    "emt": "EMT jobs",
    "phlebotomy": "phlebotomist jobs",
    # MA-EMT is hospital-only, so ask for hospital MA roles specifically.
    "ma_emt": "hospital medical assistant jobs",
}


#: Boards to fall back to, best first, when there is no direct employer link.
PREFERRED_PUBLISHERS = ("indeed", "linkedin", "ziprecruiter", "glassdoor", "monster", "snagajob")

#: Hosts that only mirror other boards' listings; used only as a last resort.
MIRROR_HOSTS = ("jobleads.com", "learn4good.com", "talent.com", "jooble.org", "lensa.com", "bebee.com")


def _best_url(job: dict[str, Any]) -> str:
    """Employer's own link first, then a major board, mirrors last."""

    opts = [o for o in job.get("apply_options") or [] if o.get("apply_link")]
    for opt in opts:
        if opt.get("is_direct"):
            return opt["apply_link"]
    for name in PREFERRED_PUBLISHERS:
        for opt in opts:
            if name in (opt.get("publisher") or "").lower().replace(" ", ""):
                return opt["apply_link"]
    default = job.get("job_apply_link") or ""
    if any(h in default for h in MIRROR_HOSTS):
        for opt in opts:
            if not any(h in opt["apply_link"] for h in MIRROR_HOSTS):
                return opt["apply_link"]
    return default


@register_scraper
class JSearchScraper(BaseScraper):
    name = "jsearch"
    complete_listing = False
    official_api = True

    def scrape(self) -> list[dict[str, Any]]:
        keys = env("JSEARCH_API_KEY")
        if not keys:
            logger.info("jsearch: JSEARCH_API_KEY not set; skipping")
            return []
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for area in search_areas():
            for query in TRACK_QUERIES.values():
                data = self.fetch_json(
                    API,
                    params={
                        "query": f"{query} in {area.location}",
                        "num_pages": 1,
                        "country": "us",
                        "date_posted": "week",
                        "radius": area.radius_km,
                    },
                    headers={"x-api-key": keys["JSEARCH_API_KEY"]},
                )
                for job in (data.get("data") or {}).get("jobs") or []:
                    jid = job.get("job_id")
                    if not jid or jid in seen:
                        continue
                    seen.add(jid)
                    op = make_opening(
                        source=self.name,
                        url=_best_url(job),
                        employer=job.get("employer_name", ""),
                        title=job.get("job_title", ""),
                        city=job.get("job_city"),
                        location=None,
                        state=_state(job.get("job_state")),
                        schedule=job.get("job_employment_type"),
                        date_posted=job.get("job_posted_at_datetime_utc"),
                        raw={
                            "job_id": jid,
                            "publisher": job.get("job_publisher"),
                            "apply_options": [
                                {"publisher": o.get("publisher"), "url": o.get("apply_link")}
                                for o in job.get("apply_options") or []
                            ],
                            "salary": [job.get("job_min_salary"), job.get("job_max_salary"),
                                       job.get("job_salary_period")],
                        },
                    )
                    if op:
                        out.append(op)
        return out


def _state(value: Any) -> Any:
    if not value:
        return None
    v = str(value).strip()
    return "WA" if v.upper() in {"WA", "WASHINGTON"} else v
