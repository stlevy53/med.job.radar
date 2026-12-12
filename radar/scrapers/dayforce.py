"""Dayforce candidate portals (public, no key). First target: Bloodworks.

Two steps, both what the portal itself does in the browser:

1. GET ``https://jobs.dayforcehcm.com/en-US/<namespace>/CANDIDATEPORTAL`` and
   read the embedded ``__NEXT_DATA__`` JSON for the site settings
   (namespace, job board code, board id). If the page already embeds the
   posting list, use it and stop.
2. Otherwise POST ``/api/geo/<namespace>/jobposting/search`` with those
   settings and page through the results.

The whole board comes back, so this is a complete listing. ``ats_id`` is the
portal namespace (``bloodworks``).
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Iterable, Optional

from ..employers import employers_for_ats
from ._common import make_opening, pick_location, source_disabled
from ._parsing import parse_city_state
from .base import BaseScraper, register_scraper

logger = logging.getLogger(__name__)

ORIGIN = "https://jobs.dayforcehcm.com"
_NEXT_RE = re.compile(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S)
MAX_PAGES = 10

_ID_KEYS = ("jobPostingId", "postingId", "id", "externalJobPostingId", "jobId")
_TITLE_KEYS = ("jobTitle", "title", "postingTitle", "requisitionTitle")
_DATE_KEYS = ("postingStartTimestampUTC", "postingStartDateUTC", "postingDate", "postedDate", "publishDate")


def next_data(html: str) -> Optional[dict[str, Any]]:
    m = _NEXT_RE.search(html or "")
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except ValueError:
        return None


def _queries(nd: dict[str, Any]) -> list[dict[str, Any]]:
    return (((nd.get("props") or {}).get("pageProps") or {}).get("dehydratedState") or {}).get("queries") or []


def site_info(nd: dict[str, Any]) -> dict[str, Any]:
    for q in _queries(nd):
        key = (q.get("queryKey") or [""])[0]
        if key == "site-info":
            data = (q.get("state") or {}).get("data") or {}
            return data.get("result") if isinstance(data.get("result"), dict) else data
    return {}


def _first(d: dict[str, Any], keys: Iterable[str]) -> Any:
    for k in keys:
        if d.get(k) not in (None, ""):
            return d[k]
    return None


def posting_list(obj: Any) -> list[dict[str, Any]]:
    """Find the list of posting dicts in an API response or embedded query."""

    if isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj) and any(_first(x, _TITLE_KEYS) for x in obj):
            return obj
        return []
    if isinstance(obj, dict):
        for key in ("jobPostings", "jobPostingSummaries", "postings", "items", "results"):
            found = posting_list(obj.get(key))
            if found:
                return found
        for key in ("searchResult", "result", "data", "state"):
            found = posting_list(obj.get(key))
            if found:
                return found
    return []


def embedded_postings(nd: dict[str, Any]) -> list[dict[str, Any]]:
    for q in _queries(nd):
        key = str((q.get("queryKey") or [""])[0]).lower()
        if "posting" in key or "search" in key or "job" in key:
            found = posting_list(q.get("state"))
            if found:
                return found
    return []


def _location(p: dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    cands = []
    for loc in (p.get("postingLocations") or []) + (p.get("locations") or []):
        if isinstance(loc, dict):
            cands.append((loc.get("city") or loc.get("cityName"), loc.get("state") or loc.get("stateCode")))
    for key in ("location", "locationName", "cityState", "displayLocation"):
        if isinstance(p.get(key), str):
            cands.append(parse_city_state(p[key]))
    cands = [(c, _st(s)) for c, s in cands]
    return pick_location(cands)


def _st(s: Any) -> Optional[str]:
    if not s:
        return None
    return parse_city_state(f"x, {s}")[1]


@register_scraper
class DayforceScraper(BaseScraper):
    name = "dayforce"

    def scrape(self) -> list[dict[str, Any]]:
        reason = source_disabled(self.name)
        if reason:
            logger.info("dayforce: disabled (%s)", reason)
            return []
        out: list[dict[str, Any]] = []
        for emp in employers_for_ats("dayforce"):
            ns = emp.ats_id
            board_url = f"{ORIGIN}/en-US/{ns}/CANDIDATEPORTAL"
            nd = next_data(self.get(board_url)) or {}
            postings = embedded_postings(nd)
            info = site_info(nd)
            board = info.get("careerSiteXRefCode") or "CANDIDATEPORTAL"
            culture = info.get("cultureCode") or "en-US"
            if not postings:
                postings = self._search(ns, board, culture, info, board_url)
            for p in postings:
                pid = _first(p, _ID_KEYS)
                url = p.get("jobPostingUrl") or (f"{ORIGIN}/{culture}/{ns}/{board}/jobs/{pid}" if pid else None)
                city, state = _location(p)
                op = make_opening(
                    source=self.name,
                    url=url,
                    employer=emp.name,
                    title=str(_first(p, _TITLE_KEYS) or ""),
                    city=city,
                    state=state,
                    schedule=p.get("employmentType") or p.get("payClassName"),
                    date_posted=_first(p, _DATE_KEYS),
                    raw={"id": pid},
                )
                if op:
                    out.append(op)
            logger.info("dayforce/%s: %d board postings", ns, len(postings))
        return out

    def _search(self, ns: str, board: str, culture: str, info: dict[str, Any], referer: str) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {
            "clientNamespace": info.get("clientNamespace") or ns,
            "jobBoardCode": board,
            "cultureCode": culture,
            "paginationStart": 0,
            "distanceUnit": 0,
        }
        if info.get("jobBoardId"):
            payload["jobBoardId"] = info["jobBoardId"]
        out: list[dict[str, Any]] = []
        for _ in range(MAX_PAGES):
            data = self.fetch_json(
                f"{ORIGIN}/api/geo/{ns}/jobposting/search",
                method="POST",
                json_body=payload,
                headers={"Accept": "application/json", "Content-Type": "application/json",
                         "Origin": ORIGIN, "Referer": referer},
            )
            page = posting_list(data)
            if not page:
                break
            out.extend(page)
            payload["paginationStart"] += len(page)
            total = data.get("maxCount") or data.get("totalCount") or data.get("count") if isinstance(data, dict) else None
            if total is not None and payload["paginationStart"] >= int(total):
                break
        return out
