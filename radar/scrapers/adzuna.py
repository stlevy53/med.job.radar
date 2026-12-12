"""Adzuna official job search API (free key, ~1,000 calls/month).

The wide net: catches employers we have not listed. Requires
``ADZUNA_APP_ID`` and ``ADZUNA_APP_KEY``; skipped cleanly when missing.
Partial listing (top matches only).

Call budget: per search area, one ``what_or`` call for each track's
single-word keywords plus one ``what_phrase`` call per multi-word keyword.
With the default config that is 10 calls per area, 20 per day, ~600/month.

Free-tier limits: 25/minute, 250/day, 1,000/week, 2,500/month. Calls are
spaced 3s apart so one scan (20 calls) stays under the per-minute cap. Every
deploy and probe run also scans, so avoid more than ~10 runs a day.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ..employers import search_keywords
from ._common import env, make_opening, search_areas
from .base import BaseScraper, register_scraper

logger = logging.getLogger(__name__)

API = "https://api.adzuna.com/v1/api/jobs/us/search/1"
_TAG_RE = re.compile(r"<[^>]+>")


def clean_url(url: str) -> str:
    """Drop tracking params. Adzuna puts our app id in ``utm_source``; the
    site is public, so it must never reach a stored ``source_url``."""

    parts = urlsplit(url)
    keep = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not k.lower().startswith("utm_")]
    return urlunsplit(parts._replace(query=urlencode(keep)))


def split_area(area: list[str]) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """``["US", "Washington", "King County", "Seattle"]`` -> (city, county, state).

    Depth varies: some entries skip the county (``["US", "Washington",
    "Sheridan Park"]``), so a level counts as the county only if it says so.
    """

    state = None
    if len(area) > 1:
        state = "WA" if area[1] == "Washington" else area[1]
    county = city = None
    for level in area[2:]:
        if level.endswith(" County"):
            county = level[: -len(" County")]
        else:
            city = level
    return city, county, state


def _queries() -> list[dict[str, str]]:
    """Expand the keyword config into Adzuna query params."""

    out: list[dict[str, str]] = []
    for kws in search_keywords().values():
        single = [k for k in kws if " " not in k.strip()]
        multi = [k for k in kws if " " in k.strip()]
        if single:
            out.append({"what_or": " ".join(single)})
        out.extend({"what_phrase": k} for k in multi)
    return out


@register_scraper
class AdzunaScraper(BaseScraper):
    name = "adzuna"
    complete_listing = False
    official_api = True

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("rate_limit", 3.0)
        super().__init__(*args, **kwargs)

    def scrape(self) -> list[dict[str, Any]]:
        keys = env("ADZUNA_APP_ID", "ADZUNA_APP_KEY")
        if not keys:
            logger.info("adzuna: ADZUNA_APP_ID / ADZUNA_APP_KEY not set; skipping")
            return []
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for area in search_areas():
            for q in _queries():
                data = self.fetch_json(
                    API,
                    params={
                        "app_id": keys["ADZUNA_APP_ID"],
                        "app_key": keys["ADZUNA_APP_KEY"],
                        "results_per_page": 50,
                        "where": area.location,
                        "distance": area.radius_km,
                        "max_days_old": 30,
                        "content-type": "application/json",
                        **q,
                    },
                )
                for job in data.get("results") or []:
                    url = clean_url(job.get("redirect_url") or "")
                    if not url or url in seen:
                        continue
                    seen.add(url)
                    city, county, state = split_area((job.get("location") or {}).get("area") or [])
                    op = make_opening(
                        source=self.name,
                        url=url,
                        employer=(job.get("company") or {}).get("display_name", ""),
                        title=_TAG_RE.sub("", job.get("title", "")),
                        city=city,
                        state=state,
                        county=county,
                        schedule=" ".join(
                            str(x).replace("_", " ") for x in (job.get("contract_time"), job.get("contract_type")) if x
                        ),
                        date_posted=job.get("created"),
                        raw={
                            "id": job.get("id"),
                            "salary_min": job.get("salary_min"),
                            "salary_max": job.get("salary_max"),
                            # "1" = Adzuna's estimate; the dashboard only shows stated pay.
                            "salary_predicted": job.get("salary_is_predicted"),
                        },
                    )
                    if op:
                        out.append(op)
        return out
