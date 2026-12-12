"""Role classifier: is a job title an EMT or phlebotomy job she can apply for?

Given a title (and optionally the employer), :func:`classify` returns:

* ``tracks``: ``("emt",)``, ``("phlebotomy",)``, both, or ``()``.
* ``credential``: what the job asks for, as a short label
  (``EMT``, ``EMT or EMR``, ``MA-P``, ``Will train``, ``None listed``).
* ``excluded``: a short reason when a title names a track but the job is not
  one to show (volunteer, teaching, nursing licence, ...). ``None`` otherwise.

Rules were built against real postings from the first live scans (see
``tests/fixtures/labeled_titles.yaml``). Classification runs both when a
source builds an opening and when the dashboard renders, so changing a rule
here re-checks every stored posting on the next build without a migration.

WA context encoded here: drawing blood requires a DOH medical-assistant
credential (MA-P or MA-C; an MA-R cannot do phlebotomy), so phlebotomy roles
default to ``MA-P``. Trainee and phlebotomy-school roles are ``Will train``.

Medical assistant roles go on the EMT track as ``MA-EMT``: an EMT can get
the MA-EMT credential with no extra training (WAC 246-827-0530/0540), but it
is valid **only in a licensed hospital** (or an ED under a hospital's
licence). Live data showed most MA postings are clinic jobs, so the rule is
strict (decided 2026-12-12):

* title names a hospital setting, or asks for MA-EMT -> ``MA-EMT``
* employer is a hospital system (``hospital_systems`` in employers.yaml) and
  neither title nor employer says clinic -> ``MA-EMT (check setting)``
* anything else (clinic networks, practices, medical groups, staffing
  agencies) -> excluded

Roles asking for a Certified MA (CMA, MA-C) are excluded: that is a different
credential.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

__all__ = ["Role", "classify", "title_tracks", "TRACK_LABELS"]

TRACK_LABELS = {"emt": "EMT", "phlebotomy": "Phlebotomy", "both": "EMT + Phlebotomy"}

_I = re.IGNORECASE | re.VERBOSE

# --------------------------------------------------------------------------- #
# Track signals
# --------------------------------------------------------------------------- #
_EMT_RE = re.compile(
    r"""
    \bEMTs?\b
    | emergency\s+medical\s+tech
    | \b(?:ED|ER)\s+tech
    | emergency\s+(?:dept\.?|department|room)\s+tech
    | ambulance\s+(?:attendant|technician)
    | \bBLS\s+(?:crew|technician)
    | event\s+medic
    | emergency\s+medical\s+responder
    | \bsite\s+medic
    | on-?site\s+medical\s+representative     # Amazon OMR: requires EMT
    | \bER\b[\w\s/-]{0,15}\btech\b             # "ER Med Surg Tech"
    """,
    _I,
)
_EMR_RE = re.compile(r"emergency\s+medical\s+responder|\bEMR\b", _I)

_PHLEB_RE = re.compile(
    r"""
    phlebotom
    | blood\s+collection
    | collection\s+specialist
    | patient\s+service\s+(?:tech|technician|representative)
    | specimen\s+(?:collect|process)
    | \blab(?:oratory)?\s+(?:assistant|associate|aide)\b
    | donor\s+(?:center|care|services?)\s+(?:tech|technician|specialist)
    | plasma\s+center\s+tech
    | \bMA[-\s]?P\b
    """,
    _I,
)

# --------------------------------------------------------------------------- #
# Exclusions (checked in order; first match wins)
# --------------------------------------------------------------------------- #
_EXCLUDE: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bnon[-\s]?phlebotom", _I), "Not a phlebotomy role"),
    (re.compile(r"\bvolunteer", _I), "Volunteer (unpaid)"),
    (re.compile(r"educator|instructor|faculty|adjunct|teacher|simulation|\bI\s*/\s*O\b", _I), "Teaching role"),
    (re.compile(r"fire\s*fighter|\bFF/", _I), "Fire department role (see fd.job.radar)"),
    (re.compile(r"\bsecurity\b|protective\s+agent", _I), "Security role"),
    (re.compile(r"\b(?:RN|LPN|registered\s+nurse|nurse)\b", _I), "Nursing licence required"),
    (re.compile(r"\b(?:manager|director|supervisor)\b", _I), "Management role"),
    (re.compile(r"technologist|scientist|\bML[ST]\b", _I), "Lab science degree required"),
    (re.compile(r"dispatch", _I), "Dispatch role"),
)

_PARAMEDIC_RE = re.compile(r"paramedic", _I)

# --------------------------------------------------------------------------- #
# Medical assistant roles (MA-EMT)
# --------------------------------------------------------------------------- #
_MA_RE = re.compile(r"medical\s+assistant|\bMA[-\s]?EMT\b", _I)
_MA_CERTIFIED_RE = re.compile(
    r"\bCMA\b|certified\s+medical\s+assistant|\bMA[-\s]?C\b|medical\s+assistant[\s(-]+certified", _I
)
_HOSPITAL_RE = re.compile(
    r"hospital|medical\s+center|\bmed\s+ctr\b|inpatient|emergency|\bED\b|\bER\b|\bICU\b|"
    r"\bunit\b|surgical\s+services|perioperative|pre-?op|post-?op|\bPACU\b|trauma|acute\s+care",
    _I,
)
_CLINIC_RE = re.compile(
    r"clinic|primary\s+care|family\s+(?:medicine|practice)|pediatric|dermatolog|urgent\s+care|dental|"
    r"chiropract|optometr|ophthalm|orthodont|fertility|podiatr|med\s*spa|aesthetic|telehealth|"
    r"medical\s+group|physicians?\b|outpatient|specialty\s+care|vein|weight\s+loss|veterinar|"
    r"ob\s*/?\s*gyn|\bP\.?C\.?$|\bPLLC\b|\bOBCC\b|odessa\s+brown",
    _I,
)
MA_EMT = "MA-EMT"
MA_EMT_CHECK = "MA-EMT (check setting)"
_TRAINING_RE = re.compile(r"trainee|phlebotomy\s+school|will\s+train|paid\s+training|apprentice", _I)
_DRAWS_RE = re.compile(r"phlebotom|blood\s+collection|collection\s+specialist|\bMA[-\s]?P\b|patient\s+service", _I)


@dataclass(frozen=True)
class Role:
    tracks: tuple[str, ...] = ()
    credential: Optional[str] = None
    excluded: Optional[str] = None

    @property
    def shown(self) -> bool:
        """True when the posting belongs on the dashboard."""

        return bool(self.tracks) and not self.excluded

    @property
    def track_key(self) -> Optional[str]:
        if not self.tracks:
            return None
        return "both" if len(self.tracks) > 1 else self.tracks[0]


def classify(title: Optional[str], employer: Optional[str] = None) -> Role:
    """Classify one job title. See module docstring for the outputs."""

    t = " ".join((title or "").split())
    if not t:
        return Role()

    if re.search(r"\bMA[-\s]?EMT\b", t, re.I):
        return _classify_ma(t, employer)

    tracks: list[str] = []
    if _EMT_RE.search(t):
        tracks.append("emt")
    if _PHLEB_RE.search(t):
        tracks.append("phlebotomy")
    if not tracks and _MA_RE.search(t):
        return _classify_ma(t, employer)
    if not tracks:
        if _PARAMEDIC_RE.search(t):
            return Role(excluded="Paramedic required")
        return Role()

    for pattern, reason in _EXCLUDE:
        if pattern.search(t):
            return Role(tracks=tuple(tracks), excluded=reason)

    return Role(tracks=tuple(tracks), credential=_credential(t, tracks, employer))


@lru_cache(maxsize=1)
def _hospital_systems() -> Optional[re.Pattern[str]]:
    from .employers import load_config

    pats = [p for p in (load_config().get("hospital_systems") or []) if p]
    return re.compile("|".join(f"(?:{p})" for p in pats), re.I) if pats else None


def _is_hospital_system(employer: str) -> bool:
    pat = _hospital_systems()
    return bool(pat and employer and pat.search(employer.strip()))


def _classify_ma(t: str, employer: Optional[str]) -> Role:
    """Medical assistant title with no EMT/phlebotomy signal -> MA-EMT rules."""

    tracks = ("emt",)
    for pattern, reason in _EXCLUDE:
        if pattern.search(t):
            return Role(tracks=tracks, excluded=reason)
    if _MA_CERTIFIED_RE.search(t):
        return Role(tracks=tracks, excluded="Certified MA (MA-C) required")
    emp = employer or ""
    if _CLINIC_RE.search(t) or _CLINIC_RE.search(emp):
        return Role(tracks=tracks, excluded="Clinic MA (MA-EMT is hospital-only)")
    if re.search(r"\bMA[-\s]?EMT\b", t, re.I) or _HOSPITAL_RE.search(t):
        return Role(tracks=tracks, credential=MA_EMT)
    if _is_hospital_system(emp):
        return Role(tracks=tracks, credential=MA_EMT_CHECK)
    return Role(tracks=tracks, excluded="Not a hospital employer (MA-EMT is hospital-only)")


def _credential(t: str, tracks: list[str], employer: Optional[str]) -> str:
    if _TRAINING_RE.search(t) or (employer or "").lower().startswith("bloodworks"):
        return "Will train"
    parts = []
    if "emt" in tracks:
        parts.append("EMT or EMR" if _EMR_RE.search(t) and not re.search(r"\bEMT\b", t, re.I) else "EMT")
    if "phlebotomy" in tracks:
        parts.append("MA-P" if _DRAWS_RE.search(t) else "None listed")
    return " + ".join(parts)


def title_tracks(title: Optional[str]) -> list[str]:
    """Tracks for a title that should be shown; ``[]`` if off-track or excluded.

    Kept for callers written against the Phase 2 title gate.
    """

    role = classify(title)
    return list(role.tracks) if role.shown else []
