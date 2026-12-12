"""Data model and shared shapes for Med Job Radar.

This module defines the three shared contracts every downstream agent
builds against:

1. :class:`Opening` — the SQLAlchemy ORM model / DB schema.
2. :class:`NormalizedOpening` — the dataclass scrapers return (or the
   equivalent plain dict, see :data:`NORMALIZED_FIELDS`).
3. :func:`compute_uid` — the canonical identity hash.

Scrapers produce *normalized openings* (dicts, or ``NormalizedOpening``
instances converted via :meth:`NormalizedOpening.to_dict`). The DB layer
(:mod:`radar.db`) is responsible for computing the ``uid`` and managing
the tracking timestamps (``first_seen`` / ``last_seen`` / ``last_changed``).
"""

from __future__ import annotations

import enum
import hashlib
import json
from dataclasses import dataclass, field, asdict
from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import Date, DateTime, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


# --------------------------------------------------------------------------- #
# Canonical enums / allowed values
# --------------------------------------------------------------------------- #
class RoleType(str, enum.Enum):
    """Allowed values for ``Opening.role_type`` (employment type).

    Hospital, lab and ambulance postings almost always state this, and it is
    one of the first things a candidate filters on.
    """

    FULL_TIME = "full_time"
    PART_TIME = "part_time"
    PER_DIEM = "per_diem"
    TEMPORARY = "temporary"
    OTHER = "other"


class Status(str, enum.Enum):
    """Allowed values for ``Opening.status``."""

    OPEN = "open"
    CONTINUOUS = "continuous"
    UPCOMING = "upcoming"
    CLOSED = "closed"


#: User-facing labels for ``role_type`` values (dashboard tags + dropdown).
ROLE_TYPE_LABELS: dict[str, str] = {
    RoleType.FULL_TIME.value: "Full-time",
    RoleType.PART_TIME.value: "Part-time",
    RoleType.PER_DIEM.value: "Per diem",
    RoleType.TEMPORARY.value: "Temporary",
    RoleType.OTHER.value: "Other",
}

#: Frozen sets of the allowed string values, handy for validation.
ROLE_TYPES: frozenset[str] = frozenset(rt.value for rt in RoleType)
STATUSES: frozenset[str] = frozenset(s.value for s in Status)

#: Sensible defaults when a scraper cannot determine the value.
DEFAULT_ROLE_TYPE = RoleType.OTHER.value
DEFAULT_STATUS = Status.OPEN.value


# --------------------------------------------------------------------------- #
# Identity
# --------------------------------------------------------------------------- #
def compute_uid(
    source: str,
    employer_name: str,
    position_title: str,
    source_url: str,
) -> str:
    """Return the stable identity hash for an opening.

    The uid is a SHA-256 hex digest of the four identity fields, lower-cased
    and stripped so trivial whitespace/case differences collapse to the same
    row. This is what makes upserts idempotent across scan runs.
    """

    parts = [
        (source or "").strip().lower(),
        (employer_name or "").strip().lower(),
        (position_title or "").strip().lower(),
        (source_url or "").strip().lower(),
    ]
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()
    return digest


# --------------------------------------------------------------------------- #
# ORM model
# --------------------------------------------------------------------------- #
class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


class Opening(Base):
    """A single EMT / phlebotomy job opening.

    Field groups mirror the plan's data model:

    * Identity: ``uid``
    * Location: ``employer_name``, ``city``, ``county``, ``state``
    * Role: ``position_title``, ``role_type``, ``vacancies``
    * Status: ``status``, ``source``, ``source_url``
    * Dates: ``date_posted``, ``application_deadline``
    * Tracking: ``first_seen``, ``last_seen``, ``last_changed``, ``raw_json``
    """

    __tablename__ = "openings"

    # Identity
    uid: Mapped[str] = mapped_column(String(64), primary_key=True)

    # Location
    employer_name: Mapped[str] = mapped_column(String(255), index=True)
    city: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    county: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    state: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)

    # Role
    position_title: Mapped[str] = mapped_column(String(255))
    role_type: Mapped[str] = mapped_column(String(32), default=DEFAULT_ROLE_TYPE, index=True)
    vacancies: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    # Status
    status: Mapped[str] = mapped_column(String(32), default=DEFAULT_STATUS, index=True)
    source: Mapped[str] = mapped_column(String(64), index=True)
    source_url: Mapped[str] = mapped_column(String(1024))

    # Dates
    date_posted: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    application_deadline: Mapped[Optional[date]] = mapped_column(Date, nullable=True)

    # Tracking (managed by radar.db)
    first_seen: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_seen: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_changed: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    raw_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return (
            f"<Opening {self.uid[:8]} {self.employer_name!r} "
            f"{self.position_title!r} status={self.status} source={self.source}>"
        )

    def to_dict(self) -> dict[str, Any]:
        """Return a plain dict of all columns (dashboard / API friendly)."""

        return {c.name: getattr(self, c.name) for c in self.__table__.columns}


# --------------------------------------------------------------------------- #
# Scraper output shape
# --------------------------------------------------------------------------- #
#: The keys a scraper is expected to provide in each normalized opening dict.
#: ``uid`` and the ``first_seen``/``last_seen``/``last_changed`` timestamps are
#: intentionally NOT part of this shape — the DB layer derives/manages them.
NORMALIZED_FIELDS: tuple[str, ...] = (
    "employer_name",
    "city",
    "county",
    "state",
    "position_title",
    "role_type",
    "vacancies",
    "status",
    "source",
    "source_url",
    "date_posted",
    "application_deadline",
    "raw_json",
)


@dataclass
class NormalizedOpening:
    """The shape every scraper's ``scrape()`` returns (one per opening).

    Scrapers may return either ``NormalizedOpening`` instances or plain dicts
    with the same keys (see :data:`NORMALIZED_FIELDS`). Use
    :meth:`to_dict` to hand a value to :func:`radar.db.upsert_opening`.

    Required fields (used to compute the uid): ``source``, ``source_url``,
    ``employer_name``, ``position_title``.

    Value conventions:

    * ``role_type`` — one of :data:`ROLE_TYPES` (``full_time``/``part_time``/
      ``per_diem``/``temporary``/``other``); defaults to ``other``.
    * ``status`` — one of :data:`STATUSES` (``open``/``continuous``/
      ``upcoming``/``closed``); defaults to ``open``.
    * ``state`` — 2-letter code, e.g. ``"WA"``.
    * date fields — ``datetime.date`` or ``None``.
    * ``vacancies`` — ``int`` or ``None``.
    * ``raw`` — arbitrary JSON-serializable dict of the source payload; stored
      as ``raw_json`` text in the DB.
    """

    # Identity inputs (required)
    source: str
    source_url: str
    employer_name: str
    position_title: str

    # Location
    city: Optional[str] = None
    county: Optional[str] = None
    state: Optional[str] = "WA"

    # Role
    role_type: str = DEFAULT_ROLE_TYPE
    vacancies: Optional[int] = None

    # Status
    status: str = DEFAULT_STATUS

    # Dates
    date_posted: Optional[date] = None
    application_deadline: Optional[date] = None

    # Raw source payload (serialized to raw_json on write)
    raw: dict[str, Any] = field(default_factory=dict)

    def compute_uid(self) -> str:
        """Return this opening's identity hash."""

        return compute_uid(
            self.source, self.employer_name, self.position_title, self.source_url
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the normalized dict consumed by :func:`radar.db.upsert_opening`.

        The ``raw`` dict is serialized to a JSON string under ``raw_json``.
        """

        data = asdict(self)
        raw = data.pop("raw", None)
        data["raw_json"] = json.dumps(raw, default=str) if raw else None
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "NormalizedOpening":
        """Build a ``NormalizedOpening`` from a plain dict.

        Accepts either a ``raw`` dict or a serialized ``raw_json`` string.
        Unknown keys are ignored.
        """

        raw = data.get("raw")
        if raw is None and data.get("raw_json"):
            try:
                raw = json.loads(data["raw_json"])
            except (TypeError, ValueError):
                raw = {}
        known = {f: data[f] for f in _DATACLASS_FIELDS if f in data}
        known["raw"] = raw or {}
        return cls(**known)


_DATACLASS_FIELDS: frozenset[str] = frozenset(
    NormalizedOpening.__dataclass_fields__.keys()
)
