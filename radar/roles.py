"""First-pass title gate: does a job title belong to the EMT or phlebotomy track?

Phase 2 uses this to keep sources from flooding the DB with dispatchers,
nurses and fleet techs. It is deliberately simple: a title either names an
EMT/phlebotomy role or it is dropped. Phase 3 (PLAN.md) replaces this with a
classifier that also tags the credential needed and excludes paramedic-only,
RN and lab-scientist roles.
"""

from __future__ import annotations

import re
from typing import Optional

__all__ = ["title_tracks"]

_EMT_RE = re.compile(
    r"""
    \bEMTs?\b
    | emergency\s+medical\s+tech
    | \b(?:ED|ER)\s+tech
    | emergency\s+(?:dept\.?|department|room)\s+tech
    | ambulance\s+(?:attendant|technician|driver/?emt)
    | \bBLS\s+(?:crew|technician)
    | event\s+medic
    """,
    re.IGNORECASE | re.VERBOSE,
)

_PHLEB_RE = re.compile(
    r"""
    phlebotom
    | blood\s+collection
    | collection\s+specialist
    | patient\s+service\s+(?:tech|technician|representative)
    | specimen\s+(?:collect|process)
    | \blab(?:oratory)?\s+(?:assistant|aide)\b
    | donor\s+(?:center|care|services?)\s+(?:tech|technician|specialist)
    | plasma\s+center\s+tech
    | \bMA[-\s]?P\b
    """,
    re.IGNORECASE | re.VERBOSE,
)


def title_tracks(title: Optional[str]) -> list[str]:
    """Return the tracks a title belongs to: ``["emt"]``, ``["phlebotomy"]``,
    both, or ``[]`` (drop it)."""

    if not title:
        return []
    tracks = []
    if _EMT_RE.search(title):
        tracks.append("emt")
    if _PHLEB_RE.search(title):
        tracks.append("phlebotomy")
    return tracks
