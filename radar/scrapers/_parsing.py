"""Shared parsing helpers for the concrete scrapers.

These are small, dependency-light utilities (stdlib + BeautifulSoup only) used
by more than one scraper: JSON-LD ``JobPosting`` extraction, tolerant date
parsing, and employment-type classification.

Everything here is defensive: helpers return ``None``/empty rather than raising
so a single malformed field never aborts a whole scrape.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any, Iterable, Optional

from bs4 import BeautifulSoup

from radar.models import RoleType

__all__ = [
    "make_soup",
    "clean_text",
    "extract_jsonld_objects",
    "extract_job_postings",
    "parse_date",
    "find_first_date",
    "find_deadline_date",
    "parse_city_state",
    "classify_role_type",
    "extract_int",
    "tidy_title",
]


# --------------------------------------------------------------------------- #
# HTML / text helpers
# --------------------------------------------------------------------------- #
def make_soup(html: str) -> BeautifulSoup:
    """Return a BeautifulSoup tree, preferring lxml, falling back to stdlib."""

    try:
        return BeautifulSoup(html, "lxml")
    except Exception:  # pragma: no cover - lxml is a declared dep
        return BeautifulSoup(html, "html.parser")


_WS_RE = re.compile(r"\s+")


def clean_text(value: Optional[str]) -> str:
    """Collapse whitespace and strip; ``None`` -> ``""``."""

    if not value:
        return ""
    # Normalize non-breaking spaces and similar before collapsing.
    value = value.replace("\xa0", " ").replace("\u200b", " ")
    return _WS_RE.sub(" ", value).strip()


# --------------------------------------------------------------------------- #
# JSON-LD
# --------------------------------------------------------------------------- #
def extract_jsonld_objects(soup: BeautifulSoup) -> list[dict[str, Any]]:
    """Return every JSON object found in ``<script type=application/ld+json>``.

    Tolerates trailing commas / duplicated blocks and flattens ``@graph``
    containers. Each element of the returned list is a ``dict``.
    """

    objects: list[dict[str, Any]] = []
    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = tag.string or tag.get_text() or ""
        raw = raw.strip()
        if not raw:
            continue
        data = _loads_lenient(raw)
        if data is None:
            continue
        for obj in _iter_jsonld(data):
            if isinstance(obj, dict):
                objects.append(obj)
    return objects


def _loads_lenient(raw: str) -> Any:
    """json.loads with a couple of common-corruption fallbacks."""

    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        pass
    # Remove trailing commas before } or ] which some CMSes emit.
    cleaned = re.sub(r",\s*([}\]])", r"\1", raw)
    try:
        return json.loads(cleaned)
    except (TypeError, ValueError):
        return None


def _iter_jsonld(data: Any) -> Iterable[Any]:
    if isinstance(data, list):
        for item in data:
            yield from _iter_jsonld(item)
    elif isinstance(data, dict):
        if "@graph" in data and isinstance(data["@graph"], list):
            for item in data["@graph"]:
                yield from _iter_jsonld(item)
        yield data


def _is_job_posting(obj: dict[str, Any]) -> bool:
    t = obj.get("@type")
    if isinstance(t, list):
        return any(str(x).lower() == "jobposting" for x in t)
    return str(t).lower() == "jobposting"


def extract_job_postings(soup: BeautifulSoup) -> list[dict[str, Any]]:
    """Return all schema.org ``JobPosting`` JSON-LD objects on the page."""

    return [obj for obj in extract_jsonld_objects(soup) if _is_job_posting(obj)]


# --------------------------------------------------------------------------- #
# Dates
# --------------------------------------------------------------------------- #
_MONTHS = (
    "january february march april may june july august september october "
    "november december"
).split()
_MONTH_ABBR = [m[:3] for m in _MONTHS]

# "August 14, 2026" / "Aug 14, 2026" / "August 14 2026"
_LONG_DATE_RE = re.compile(
    r"\b(" + "|".join(_MONTHS + _MONTH_ABBR) + r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})",
    re.IGNORECASE,
)
# ISO 2026-07-27 (optionally with time)
_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})")
# US 07/13/2026 or 7/13/26
_US_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b")


def parse_date(value: Optional[str]) -> Optional[date]:
    """Best-effort parse a single date out of ``value``.

    Handles ISO (``2026-07-27``), long form (``August 14, 2026``), and US
    slash form (``07/13/2026``). For a date *range* (e.g. ``March 30 - August
    16, 2026``) the LAST date found is returned (the window close). Returns
    ``None`` when nothing parses.
    """

    if not value:
        return None
    text = clean_text(value)

    # ISO first (unambiguous).
    iso = _ISO_DATE_RE.search(text)
    long_matches = list(_LONG_DATE_RE.finditer(text))
    if long_matches:
        # Prefer the LAST long-form date (range close).
        m = long_matches[-1]
        return _long_to_date(m)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError:
            return None
    us = _US_DATE_RE.search(text)
    if us:
        return _us_to_date(us)
    return None


def _long_to_date(m: "re.Match[str]") -> Optional[date]:
    month_str = m.group(1).lower()[:3]
    try:
        month = _MONTH_ABBR.index(month_str) + 1
        return date(int(m.group(3)), month, int(m.group(2)))
    except (ValueError, IndexError):
        return None


def _us_to_date(m: "re.Match[str]") -> Optional[date]:
    month, day, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if year < 100:
        year += 2000
    try:
        return date(year, month, day)
    except ValueError:
        return None


def find_first_date(text: str) -> Optional[date]:
    """Return the earliest-appearing date anywhere in ``text``."""

    if not text:
        return None
    candidates: list[tuple[int, date]] = []
    for m in _LONG_DATE_RE.finditer(text):
        d = _long_to_date(m)
        if d:
            candidates.append((m.start(), d))
    for m in _ISO_DATE_RE.finditer(text):
        try:
            candidates.append((m.start(), date(int(m.group(1)), int(m.group(2)), int(m.group(3)))))
        except ValueError:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda t: t[0])
    return candidates[0][1]


def find_deadline_date(
    text: str, keywords: Iterable[str], window: int = 90
) -> Optional[date]:
    """Find the date that follows any of ``keywords`` in ``text``.

    For each keyword occurrence (earliest first) we look at the next ``window``
    characters and return the first date found there. This keeps a
    "keyword .... <date>" pairing local even when the source pads it with dot
    leaders or extra prose, and naturally picks the window-close of a range
    like ``"March 30 - August 16, 2026"`` (only the year-bearing date matches).
    Returns ``None`` when no keyworded date is found.
    """

    if not text:
        return None
    low = text.lower()
    positions: list[int] = []
    for keyword in keywords:
        kl = keyword.lower()
        start = 0
        while True:
            idx = low.find(kl, start)
            if idx == -1:
                break
            positions.append(idx + len(kl))
            start = idx + len(kl)
    positions.sort()
    for pos in positions:
        d = find_first_date(text[pos : pos + window])
        if d:
            return d
    return None


# --------------------------------------------------------------------------- #
# Location
# --------------------------------------------------------------------------- #
def parse_city_state(locality: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """Split ``"Kirkland, WA"`` -> ``("Kirkland", "WA")``.

    Also handles ``"KENT, WASHINGTON"`` -> ``("Kent", "WA")``. Returns
    ``(city, state)`` with ``None`` for parts that cannot be determined.
    """

    text = clean_text(locality)
    if not text:
        return None, None
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if not parts:
        return None, None
    city = parts[0]
    state = None
    if len(parts) >= 2:
        state = _normalize_state(parts[1])
    city = _titlecase_city(city)
    return (city or None), state


def _normalize_state(value: str) -> Optional[str]:
    token = value.strip().upper()
    # Strip trailing zip if present ("WASHINGTON 98032" or "WA 98032").
    token = re.split(r"\s+", token)[0]
    if token in {"WA", "WASHINGTON"}:
        return "WA"
    if len(token) == 2 and token.isalpha():
        return token
    if token.title() in _US_STATE_ABBR:
        return _US_STATE_ABBR[token.title()]
    return token[:2] if token else None


def _titlecase_city(city: str) -> str:
    if not city:
        return ""
    if city.isupper() or city.islower():
        return city.title()
    return city


_US_STATE_ABBR = {"Washington": "WA"}


# --------------------------------------------------------------------------- #
# Employment-type classification
# --------------------------------------------------------------------------- #
_PER_DIEM_RE = re.compile(r"\b(per[\s-]?diem|prn|on[\s-]?call|casual|relief|float pool)\b", re.I)
_TEMP_RE = re.compile(r"\b(temp|temporary|seasonal|travel(?:er)?|contract|locum)\b", re.I)
_PART_RE = re.compile(r"\b(part[\s-]?time|\.[1-7]\s*fte|0\.[1-7]\s*fte|pt)\b", re.I)
_FULL_RE = re.compile(r"\b(full[\s-]?time|1\.0\s*fte|ft)\b", re.I)


def classify_role_type(*texts: Optional[str]) -> str:
    """Map title / schedule text to one of the canonical ``RoleType`` values.

    Pass the title first, then any schedule/"time type" field the source
    provides (e.g. Workday's ``timeType``, Greenhouse metadata). Checked in
    order of specificity:

    * per_diem  — "per diem", "PRN", "on-call", "casual", "relief", "float pool"
    * temporary — "temp", "seasonal", "travel", "contract"
    * part_time — "part-time", "0.6 FTE", "PT"
    * full_time — "full-time", "1.0 FTE", "FT"
    * other     — nothing stated
    """

    t = " ".join(x for x in texts if x)
    if _PER_DIEM_RE.search(t):
        return RoleType.PER_DIEM.value
    if _TEMP_RE.search(t):
        return RoleType.TEMPORARY.value
    if _PART_RE.search(t):
        return RoleType.PART_TIME.value
    if _FULL_RE.search(t):
        return RoleType.FULL_TIME.value
    return RoleType.OTHER.value


_TITLE_ACRONYMS = {
    "EMT", "EMS", "AEMT", "BLS", "ALS", "ED", "ER", "MA", "MA-P", "PCT", "CNA",
    "PRN", "FTE", "LLT", "I", "II", "III", "IV",
}


def tidy_title(title: Optional[str]) -> str:
    """Title-case a SHOUTY all-caps title while preserving acronyms.

    ``"EMERGENCY DEPT TECH - EMT"`` -> ``"Emergency Dept Tech - EMT"``. Mixed-case titles (e.g. from
    JSON-LD) are returned unchanged apart from whitespace normalization.
    """

    t = clean_text(title)
    if not t or not t.isupper():
        return t
    return " ".join(_tidy_word(w) for w in t.split(" "))


def _tidy_word(word: str) -> str:
    if not word:
        return word
    for sep in ("/", "-"):
        if sep in word:
            return sep.join(_tidy_word(p) for p in word.split(sep))
    if word.upper() in _TITLE_ACRONYMS:
        return word.upper()
    return word[:1].upper() + word[1:].lower()


_INT_RE = re.compile(r"\d+")


def extract_int(value: Optional[str]) -> Optional[int]:
    """Return the first integer found in ``value`` (e.g. ``"Vacancies: 2"`` -> 2)."""

    if value is None:
        return None
    if isinstance(value, (int,)):
        return int(value)
    m = _INT_RE.search(str(value))
    return int(m.group()) if m else None
