"""NEOGOV / GovernmentJobs agency boards (public pages, no key).

``ats_id`` is the agency slug from ``governmentjobs.com/careers/<slug>``.
The public careers page renders its job list in the browser, so this calls
the same list endpoint the page loads (``/careers/home/index`` with an
``X-Requested-With`` header), which returns an HTML fragment of job links.
Searches each agency once per keyword. The employer entry's ``county``
(extra field) is applied when a posting gives no city.
"""

from __future__ import annotations

import logging
from typing import Any, Optional
from urllib.parse import quote_plus, urljoin

from ..employers import employers_for_ats, search_keywords
from ._common import make_opening
from ._parsing import clean_text, extract_job_postings, make_soup, parse_city_state
from .base import BaseScraper, register_scraper

logger = logging.getLogger(__name__)

GJ_BASE = "https://www.governmentjobs.com"


LIST_URL = f"{GJ_BASE}/careers/home/index"


def search_url(slug: str, keyword: str) -> str:
    """Human-facing search page (used as the page URL for relative links)."""

    return f"{GJ_BASE}/careers/{slug}?keywords={quote_plus(keyword)}"


def list_params(slug: str, keyword: str) -> dict[str, str]:
    return {"agency": slug, "keywords": keyword, "sort": "PostingDate", "isDescendingSort": "true"}


def _locality(jp: dict[str, Any]) -> Optional[str]:
    loc = jp.get("jobLocation")
    if isinstance(loc, list):
        loc = loc[0] if loc else None
    if isinstance(loc, dict) and isinstance(loc.get("address"), dict):
        a = loc["address"]
        return ", ".join(p for p in (a.get("addressLocality"), a.get("addressRegion")) if p)
    return None


def parse_page(html: str, *, page_url: str, employer: str, county: Optional[str]) -> list[dict[str, Any]]:
    soup = make_soup(html)
    out: list[dict[str, Any]] = []
    for jp in extract_job_postings(soup):
        op = make_opening(
            source="neogov",
            url=clean_text(jp.get("url")) or page_url,
            employer=employer,
            title=clean_text(jp.get("title")),
            location=_locality(jp),
            county=county,
            schedule=" ".join(jp.get("employmentType") or []) if isinstance(jp.get("employmentType"), list)
            else jp.get("employmentType"),
            date_posted=jp.get("datePosted"),
            deadline=jp.get("validThrough"),
        )
        if op:
            out.append(op)
    if out:
        return out
    for a in soup.select("a[href*='/jobs/']"):
        op = make_opening(
            source="neogov",
            url=urljoin(page_url, a.get("href") or ""),
            employer=employer,
            title=clean_text(a.get_text()),
            county=county,
        )
        if op:
            out.append(op)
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
        out: list[dict[str, Any]] = []
        kw_by_track = search_keywords()
        for emp in employers_for_ats("neogov"):
            county = emp.extra.get("county")
            seen: set[str] = set()
            keywords = list(emp.extra.get("keywords") or []) or sorted(
                {k for t in emp.tracks for k in kw_by_track.get(t, [])}
            )
            for kw in keywords:
                html = self.fetch_text(
                    LIST_URL,
                    params=list_params(emp.ats_id or "", kw),
                    headers={"X-Requested-With": "XMLHttpRequest"},
                )
                url = search_url(emp.ats_id or "", kw)
                for op in parse_page(html, page_url=url, employer=emp.name, county=county):
                    if op["source_url"] not in seen:
                        seen.add(op["source_url"])
                        out.append(op)
            logger.info("neogov/%s: %d matching postings", emp.ats_id, len(seen))
        return out
