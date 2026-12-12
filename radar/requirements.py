"""Derive an EMT / Paramedic certification requirement label for an opening.

Pure, dependency-light classification computed at render/serialization time
(there is no DB column, so no migration on the persisted ``data/radar.db``).
The only inputs are data already on each :class:`~radar.models.Opening` row:
the ``position_title`` plus any text in the source's raw payload
(``raw_json``, which may be a JSON string, a dict, or missing/empty).

Buckets (see :data:`EMT_REQUIREMENT_LABELS` for user-facing labels):

* ``paramedic_required`` — Paramedic cert is required (a superset of EMT; kept
  as its own bucket so the user can distinguish it). Checked first so a
  "Firefighter/Paramedic" is never mislabeled as merely EMT.
* ``emt_required`` — EMT (or higher) cert required at time of application.
* ``not_listed`` — no clear EMT/Paramedic requirement detected (default).

Classification is intentionally conservative: only clear signals promote a row
out of ``not_listed``.
"""

from __future__ import annotations

import json
import re
from typing import Any

__all__ = [
    "classify_emt_requirement",
    "EMT_REQUIREMENT_LABELS",
    "EMT_REQUIREMENT_ORDER",
    "EMT_REQUIRED",
    "PARAMEDIC_REQUIRED",
    "NOT_LISTED",
]

EMT_REQUIRED = "emt_required"
PARAMEDIC_REQUIRED = "paramedic_required"
NOT_LISTED = "not_listed"

#: User-facing labels for each classification bucket.
EMT_REQUIREMENT_LABELS: dict[str, str] = {
    EMT_REQUIRED: "EMT required",
    PARAMEDIC_REQUIRED: "Paramedic required",
    NOT_LISTED: "Not listed",
}

#: Preferred dropdown order (EMT + Paramedic kept adjacent).
EMT_REQUIREMENT_ORDER: tuple[str, ...] = (
    EMT_REQUIRED,
    PARAMEDIC_REQUIRED,
    NOT_LISTED,
)

# "paramedic" / "EMT" as standalone tokens in a job title. This covers the
# common "Firefighter/Paramedic", "Firefighter/EMT", "Firefighter/EMT-B" forms
# (the hyphen after EMT is a word boundary).
_PARAMEDIC_TITLE = re.compile(r"\bparamedic\b", re.IGNORECASE)
_EMT_TITLE = re.compile(r"\bemt\b", re.IGNORECASE)

# Conservative requirement patterns for free description/requirements text:
# the cert word must sit next to a requirement cue ("required", "must possess",
# "current", "National Registry", "NREMT", "Washington State", ...).
_PARAMEDIC_DESC = re.compile(
    r"paramedic[^.\n]{0,40}(certification|license|required|cert\b)"
    r"|(current|possess|hold|must|national registry|nremt-?p|state)"
    r"[^.\n]{0,40}paramedic",
    re.IGNORECASE,
)
_EMT_DESC = re.compile(
    r"emt[^.\n]{0,40}(certification|license|required|cert\b)"
    r"|(current|possess|hold|must|national registry|nremt|washington state)"
    r"[^.\n]{0,40}emt",
    re.IGNORECASE,
)


def _flatten_strings(value: Any) -> list[str]:
    """Recursively collect every string value out of a nested structure."""

    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        out: list[str] = []
        for v in value.values():
            out.extend(_flatten_strings(v))
        return out
    if isinstance(value, (list, tuple)):
        out = []
        for v in value:
            out.extend(_flatten_strings(v))
        return out
    return []


def _raw_text(raw: Any) -> str:
    """Flatten a raw payload (dict, JSON string, or None) into searchable text.

    Never raises: an unparseable string is searched as-is, and missing/empty
    payloads yield an empty string.
    """

    if not raw:
        return ""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return raw  # not JSON — treat as plain requirement text
    return " ".join(_flatten_strings(raw))


def classify_emt_requirement(position_title: str, raw: Any) -> str:
    """Return the EMT-requirement bucket for one opening.

    ``position_title`` is the strongest signal (most WA postings encode the
    cert in the title, e.g. "Firefighter/EMT"). ``raw`` is the opening's raw
    payload — a ``raw_json`` string, an already-parsed dict, or ``None`` — and
    is scanned for explicit "…required" style requirement text.

    Paramedic is checked before EMT because it is the higher certification.
    """

    title = position_title or ""
    text = _raw_text(raw)

    if _PARAMEDIC_TITLE.search(title) or _PARAMEDIC_DESC.search(text):
        return PARAMEDIC_REQUIRED
    if _EMT_TITLE.search(title) or _EMT_DESC.search(text):
        return EMT_REQUIRED
    return NOT_LISTED
