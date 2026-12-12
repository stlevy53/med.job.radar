"""Employer-name canonicalization + cross-source dedupe.

Two public functions the pipeline/app layer builds against:

* :func:`canonicalize_employer_name` — collapse the ways one employer appears
  across sources (``"AMR"`` vs ``"American Medical Response, Inc."``,
  ``"Bloodworks NW"`` vs ``"Bloodworks Northwest"``) into one spelling: strip
  legal suffixes, apply a small alias table, collapse whitespace, title-case
  while keeping acronyms.
* :func:`normalize_and_dedupe` — canonicalize every opening's employer name in
  place, then collapse cross-source duplicates (same canonical employer + same
  role type + similar title + same city) into one record, keeping the
  highest-priority source and back-filling missing fields from the duplicates.

Dependency-light: stdlib :mod:`re` + :mod:`difflib` only.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any, Optional

__all__ = ["canonicalize_employer_name", "normalize_and_dedupe"]


# --------------------------------------------------------------------------- #
# Employer-name canonicalization
# --------------------------------------------------------------------------- #
#: Words kept lower-case in the middle of a name.
_LOWER_WORDS = {"of", "and", "the", "at"}

#: Tokens that should stay upper-case after title-casing.
_ACRONYMS = {"AMR", "EMS", "EMT", "UW", "UWMC", "VA", "NW", "LLC", "MD", "BLS", "ALS"}

#: Legal/corporate suffixes dropped from the end of a name.
_SUFFIX_RE = re.compile(
    r"(,?\s+(inc|incorporated|llc|l\.l\.c|corp|corporation|co|company|pllc|pc|ltd)\.?)+$",
    re.IGNORECASE,
)

#: Lower-cased alias -> canonical name. Applied after suffix stripping.
#: Extend as new spellings show up in scraped data.
EMPLOYER_ALIASES: dict[str, str] = {
    "amr": "American Medical Response",
    "american medical response": "American Medical Response",
    "global medical response": "American Medical Response",
    "bloodworks nw": "Bloodworks Northwest",
    "bloodworks": "Bloodworks Northwest",
    "uw medicine": "UW Medicine",
    "university of washington medicine": "UW Medicine",
    "nwa": "Northwest Ambulance",
    "tri-med": "Tri-Med Ambulance",
    "tri med ambulance": "Tri-Med Ambulance",
    "providence swedish": "Providence Swedish",
    "swedish": "Providence Swedish",
    "swedish medical center": "Providence Swedish",
    "va puget sound": "VA Puget Sound Health Care System",
    "va puget sound health care system": "VA Puget Sound Health Care System",
    # USAJobs reports the VA by its administration; in King/Snohomish that
    # is always the Puget Sound system (Seattle campus).
    "veterans health administration": "VA Puget Sound Health Care System",
    "veterans affairs, veterans health administration": "VA Puget Sound Health Care System",
}


def canonicalize_employer_name(name: str) -> str:
    """Return a canonical spelling of an employer name.

    Examples::

        "AMR"                               -> "American Medical Response"
        "Bloodworks NW"                     -> "Bloodworks Northwest"
        "Interpath Laboratory, Inc."        -> "Interpath Laboratory"
        "NORTHWEST AMBULANCE LLC"           -> "Northwest Ambulance"
    """

    if not name:
        return ""

    text = str(name).replace("\xa0", " ")
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+and\s+", " & ", text, flags=re.IGNORECASE)
    text = _SUFFIX_RE.sub("", text).strip().rstrip(".,")

    alias = EMPLOYER_ALIASES.get(text.lower())
    if alias:
        return alias
    # Keep intentional mixed case (e.g. "EvergreenHealth", "MultiCare").
    if not (text.isupper() or text.islower()):
        return text
    return _smart_titlecase(text)


def _smart_titlecase(text: str) -> str:
    words = text.split(" ")
    out: list[str] = []
    for i, word in enumerate(words):
        out.append(_titlecase_word(word, first=i == 0))
    return " ".join(out)


def _titlecase_word(word: str, first: bool) -> str:
    if not word:
        return word
    if word == "&":
        return word
    upper = word.upper()
    if upper in _ACRONYMS:
        return upper
    stripped = word.strip(".,")
    if not first and stripped.lower() in _LOWER_WORDS:
        return stripped.lower()
    # Pure number stays as-is.
    if word.isdigit():
        return word
    # Handle hyphenated / slashed tokens piecewise.
    for sep in ("-", "/"):
        if sep in word:
            return sep.join(_titlecase_word(part, first=False) for part in word.split(sep))
    return word[:1].upper() + word[1:].lower()


# --------------------------------------------------------------------------- #
# Cross-source dedupe
# --------------------------------------------------------------------------- #
#: Kept record wins by source priority (lower index == higher priority).
#: Direct employer feeds beat aggregators (better URLs, fresher status).
_SOURCE_PRIORITY = (
    "workday",
    "greenhouse",
    "workable",
    "dayforce",
    "neogov",
    "usajobs",
    "adzuna",
    "jsearch",
)

#: Similarity threshold for two titles (same employer + role) to be "the same".
_TITLE_RATIO = 0.82

#: Scalar fields back-filled onto the kept record from lower-priority dupes.
_FILL_FIELDS = (
    "city",
    "county",
    "state",
    "vacancies",
    "date_posted",
    "application_deadline",
)


def _priority(source: Optional[str]) -> int:
    try:
        return _SOURCE_PRIORITY.index(source or "")
    except ValueError:
        return len(_SOURCE_PRIORITY)  # unknown sources rank last


def _norm_title(title: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9]", "", (title or "").lower())


def _titles_match(a: str, b: str) -> bool:
    na, nb = _norm_title(a), _norm_title(b)
    if not na or not nb:
        return na == nb
    if na == nb or na in nb or nb in na:
        return True
    return SequenceMatcher(None, na, nb).ratio() >= _TITLE_RATIO


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def normalize_and_dedupe(openings: list[dict]) -> list[dict]:
    """Canonicalize employer names and collapse cross-source duplicates.

    Input is the concatenation of every scraper's output dicts. For each dict
    the ``employer_name`` is canonicalized in place. Duplicates (same canonical
    employer + same ``role_type`` + same city + a similar ``position_title``)
    are collapsed to a single record: the highest-priority source (see
    :data:`_SOURCE_PRIORITY`; direct employer feeds beat aggregators) is kept,
    its ``source_url`` is preserved, and any missing scalar fields are
    back-filled from the lower-priority duplicates.

    City is part of the key because large employers post the same title at
    several sites (e.g. "Blood Collection Specialist" in Seattle and Lynnwood).
    A row with no city only matches other rows with no city.

    The dict schema/keys are never changed.
    """

    # 1) Canonicalize in place.
    for opening in openings:
        if "employer_name" in opening:
            opening["employer_name"] = canonicalize_employer_name(opening.get("employer_name", ""))

    # 2) Cluster by (canonical employer, city) + compatible role_type + fuzzy
    #    title. role_type "other" (unstated) is compatible with any value:
    #    an employer board often omits it where an aggregator states it.
    clusters: list[list[dict]] = []
    index: dict[tuple[str, str], list[list[dict]]] = {}

    for opening in openings:
        employer = (opening.get("employer_name") or "").lower()
        role = (opening.get("role_type") or "other").lower()
        city = " ".join((opening.get("city") or "").lower().split())
        title = opening.get("position_title") or ""
        bucket = index.setdefault((employer, city), [])

        placed = False
        for cluster in bucket:
            roles = {(o.get("role_type") or "other").lower() for o in cluster} - {"other"}
            if role != "other" and roles and role not in roles:
                continue
            if _titles_match(cluster[0].get("position_title") or "", title):
                cluster.append(opening)
                placed = True
                break
        if not placed:
            cluster = [opening]
            bucket.append(cluster)
            clusters.append(cluster)

    # 3) Collapse each cluster to one merged record.
    result: list[dict] = []
    for cluster in clusters:
        result.append(_merge_cluster(cluster))
    return result


def _merge_cluster(cluster: list[dict]) -> dict:
    if len(cluster) == 1:
        return cluster[0]

    ordered = sorted(cluster, key=lambda o: _priority(o.get("source")))
    kept = ordered[0]

    for dup in ordered[1:]:
        for field in _FILL_FIELDS:
            if _is_empty(kept.get(field)) and not _is_empty(dup.get(field)):
                kept[field] = dup[field]
    return kept
