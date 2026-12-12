"""Load and validate ``config/employers.yaml``.

Adapters call :func:`employers_for_ats` to get the employers they should
fetch. Validation is strict on purpose: a typo in ``ats`` would otherwise make
an employer silently disappear from every scan.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import yaml

__all__ = [
    "ATS_TYPES",
    "EMPLOYER_KINDS",
    "TRACKS",
    "Employer",
    "load_config",
    "load_employers",
    "employers_for_ats",
    "search_keywords",
]

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "config" / "employers.yaml"

ATS_TYPES: frozenset[str] = frozenset(
    {"greenhouse", "workable", "workday", "dayforce", "neogov", "usajobs"}
)
EMPLOYER_KINDS: frozenset[str] = frozenset(
    {"ambulance", "hospital", "blood_center", "lab", "plasma", "government"}
)
TRACKS: frozenset[str] = frozenset({"emt", "phlebotomy"})


@dataclass(frozen=True)
class Employer:
    name: str
    kind: str
    tracks: tuple[str, ...]
    careers_url: Optional[str] = None
    ats: Optional[str] = None
    ats_id: Optional[str] = None
    verified: bool = False
    notes: Optional[str] = None
    extra: dict[str, Any] = field(default_factory=dict, compare=False)


def load_config(path: Optional[str | Path] = None) -> dict[str, Any]:
    """Return the raw parsed YAML document."""

    with open(path or DEFAULT_PATH, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _validate(entry: dict[str, Any], idx: int) -> Employer:
    name = (entry.get("name") or "").strip()
    if not name:
        raise ValueError(f"employers[{idx}]: missing name")
    kind = entry.get("kind")
    if kind not in EMPLOYER_KINDS:
        raise ValueError(f"{name}: kind {kind!r} not in {sorted(EMPLOYER_KINDS)}")
    tracks = tuple(entry.get("tracks") or ())
    bad = set(tracks) - TRACKS
    if not tracks or bad:
        raise ValueError(f"{name}: tracks must be a non-empty subset of {sorted(TRACKS)}")
    ats = entry.get("ats")
    if ats is not None and ats not in ATS_TYPES:
        raise ValueError(f"{name}: ats {ats!r} not in {sorted(ATS_TYPES)} (or null)")
    known = {"name", "kind", "tracks", "careers_url", "ats", "ats_id", "verified", "notes"}
    return Employer(
        name=name,
        kind=kind,
        tracks=tracks,
        careers_url=entry.get("careers_url"),
        ats=ats,
        ats_id=entry.get("ats_id"),
        verified=bool(entry.get("verified", False)),
        notes=entry.get("notes"),
        extra={k: v for k, v in entry.items() if k not in known},
    )


def load_employers(path: Optional[str | Path] = None) -> list[Employer]:
    """Return every employer in the config, validated. Raises on bad entries."""

    raw = load_config(path).get("employers") or []
    employers = [_validate(e, i) for i, e in enumerate(raw)]
    names = [e.name.lower() for e in employers]
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        raise ValueError(f"duplicate employer names: {sorted(dupes)}")
    return employers


def employers_for_ats(ats: str, path: Optional[str | Path] = None) -> list[Employer]:
    """Return employers on ``ats`` that have an ``ats_id`` to fetch with."""

    return [e for e in load_employers(path) if e.ats == ats and e.ats_id]


def search_keywords(path: Optional[str | Path] = None) -> dict[str, list[str]]:
    """Return ``{track: [keywords]}`` for server-side ATS searches."""

    return dict(load_config(path).get("search_keywords") or {})
