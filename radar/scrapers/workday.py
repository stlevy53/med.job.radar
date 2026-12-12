"""Workday careers sites (the public ``/wday/cxs`` JSON behind every
``*.myworkdayjobs.com`` site; no key).

``ats_id`` format in employers.yaml: ``"<tenant>.<wdN>/<Site>"``, e.g.
``overlakemedicalcenter.wd5/Overlake_External_Career_Site``.

One search per keyword, paged to the end (capped). Workday rate-limits
hard (HTTP 429), so: an employer can list its own short ``keywords`` in
employers.yaml instead of the full track lists, requests are paced 4s apart
per host, and one employer failing never takes down the others. Treated as a
partial listing because the cap can cut off very large national employers.
"""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from typing import Any, Optional

from ..employers import Employer, employers_for_ats, search_keywords
from ._common import make_opening, pick_location, source_disabled
from ._parsing import parse_city_state
from .base import BaseScraper, register_scraper

logger = logging.getLogger(__name__)

PAGE = 20
MAX_RESULTS_PER_KEYWORD = 100
DEFAULT_TRACK_WORD = {"emt": "EMT", "phlebotomy": "phlebotomist"}
_ID_RE = re.compile(r"^(?P<tenant>[a-z0-9_-]+)\.(?P<wd>wd\d+)/(?P<site>[A-Za-z0-9_-]+)$")
_POSTED_RE = re.compile(r"(\d+)\+?\s+days?\s+ago", re.I)


def parse_ats_id(ats_id: str) -> tuple[str, str, str]:
    m = _ID_RE.match(ats_id or "")
    if not m:
        raise ValueError(f"bad workday ats_id {ats_id!r}; expected tenant.wdN/Site")
    return m["tenant"], m["wd"], m["site"]


def posted_on_to_date(text: Optional[str], today: Optional[date] = None) -> Optional[date]:
    """'Posted Today' / 'Posted Yesterday' / 'Posted 3 Days Ago'. '30+' is unknown."""

    if not text:
        return None
    today = today or date.today()
    t = text.lower()
    if "today" in t:
        return today
    if "yesterday" in t:
        return today - timedelta(days=1)
    m = _POSTED_RE.search(t)
    if m and "+" not in t:
        return today - timedelta(days=int(m.group(1)))
    return None


def location_from_path(external_path: str) -> tuple[Optional[str], Optional[str]]:
    """'/job/Bellevue-WA/Phlebotomist_R1' -> ('Bellevue', 'WA')."""

    parts = (external_path or "").strip("/").split("/")
    if len(parts) < 2:
        return None, None
    seg = parts[1]
    m = re.match(r"^(?P<city>.+?)-(?P<st>[A-Z]{2})$", seg)
    if m:
        return m["city"].replace("-", " "), m["st"]
    return None, None


@register_scraper
class WorkdayScraper(BaseScraper):
    name = "workday"
    complete_listing = False

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("rate_limit", 6.0)
        kwargs.setdefault("max_attempts", 2)
        super().__init__(*args, **kwargs)
        self.employer_errors: dict[str, str] = {}

    def scrape(self) -> list[dict[str, Any]]:
        reason = source_disabled(self.name)
        if reason:
            logger.info("workday: disabled (%s)", reason)
            return []
        out: list[dict[str, Any]] = []
        kw_by_track = search_keywords()
        employers = employers_for_ats("workday")
        for emp in employers:
            try:
                out.extend(self._scrape_employer(emp, kw_by_track))
            except Exception as exc:  # noqa: BLE001 - isolate per employer
                self.employer_errors[emp.name] = f"{type(exc).__name__}: {exc}"
                logger.warning("workday/%s failed: %s", emp.ats_id, exc)
        if employers and len(self.employer_errors) == len(employers):
            raise RuntimeError(f"every Workday employer failed: {self.employer_errors}")
        return out

    def _scrape_employer(self, emp: Employer, kw_by_track: dict[str, list[str]]) -> list[dict[str, Any]]:
        tenant, wd, site = parse_ats_id(emp.ats_id or "")
        host = f"https://{tenant}.{wd}.myworkdayjobs.com"
        api = f"{host}/wday/cxs/{tenant}/{site}/jobs"
        suffix = (emp.extra.get("search_suffix") or "").strip()
        # Workday throttles after a handful of requests per IP, so default to
        # ONE search word per track; employers may override in the config.
        keywords = list(emp.extra.get("keywords") or []) or [
            DEFAULT_TRACK_WORD[t] for t in emp.tracks if t in DEFAULT_TRACK_WORD
        ]
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for kw in keywords:
            offset, total = 0, None
            while offset < MAX_RESULTS_PER_KEYWORD and (total is None or offset < total):
                data = self.fetch_json(
                    api,
                    method="POST",
                    json_body={
                        "appliedFacets": {},
                        "limit": PAGE,
                        "offset": offset,
                        "searchText": f"{kw} {suffix}".strip(),
                    },
                    headers={"Accept": "application/json", "Content-Type": "application/json"},
                )
                posts = data.get("jobPostings") or []
                total = data.get("total", 0) if total is None else total
                for p in posts:
                    path = p.get("externalPath") or ""
                    if not path or path in seen:
                        continue
                    seen.add(path)
                    city, state = pick_location(
                        [parse_city_state(p.get("locationsText")), location_from_path(path)]
                    )
                    op = make_opening(
                        source=self.name,
                        url=f"{host}/{site}{path}",
                        employer=emp.name,
                        title=p.get("title", ""),
                        city=city,
                        state=state,
                        date_posted=posted_on_to_date(p.get("postedOn")),
                        raw={"req": (p.get("bulletFields") or [None])[0], "locations": p.get("locationsText")},
                    )
                    if op:
                        out.append(op)
                if not posts:
                    break
                offset += PAGE
        logger.info("workday/%s: %d matching postings", emp.ats_id, len(out))
        return out
