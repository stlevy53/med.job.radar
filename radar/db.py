"""SQLite / SQLAlchemy storage layer for Med Job Radar.

Provides the engine + session factory (pointed at ``data/radar.db`` by
default, overridable via the ``RADAR_DB_PATH`` env var), :func:`init_db` to
create the schema, and :func:`upsert_opening`, an idempotent upsert keyed on
``uid`` that maintains the ``first_seen`` / ``last_seen`` / ``last_changed``
tracking timestamps and reports what changed so the pipeline can build a diff.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Union

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .models import (
    Base,
    DEFAULT_ROLE_TYPE,
    DEFAULT_STATUS,
    NormalizedOpening,
    Opening,
    compute_uid,
)

#: Default location of the SQLite database file (relative to CWD).
DEFAULT_DB_PATH = "data/radar.db"

#: Fields compared to decide whether a re-seen opening *meaningfully* changed
#: (and therefore whether ``last_changed`` should bump). Tracking timestamps
#: and ``raw_json`` are excluded — raw payloads can churn without a real change.
MEANINGFUL_FIELDS: tuple[str, ...] = (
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
)

#: All writable content columns (everything the scraper supplies).
_CONTENT_FIELDS: tuple[str, ...] = MEANINGFUL_FIELDS + ("raw_json",)

# Module-level lazily-initialized engine + session factory.
_engine: Optional[Engine] = None
_SessionFactory: Optional[sessionmaker] = None


def _utcnow() -> datetime:
    """Return a timezone-naive UTC timestamp for consistent storage."""

    return datetime.now(timezone.utc).replace(tzinfo=None)


def get_db_path() -> Path:
    """Resolve the DB file path from ``RADAR_DB_PATH`` or the default."""

    return Path(os.environ.get("RADAR_DB_PATH", DEFAULT_DB_PATH))


def get_engine(echo: bool = False) -> Engine:
    """Return the process-wide SQLAlchemy engine, creating it on first use.

    The parent directory of the DB file is created if missing so a fresh
    checkout works without manual setup.
    """

    global _engine, _SessionFactory
    if _engine is None:
        db_path = get_db_path()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        _engine = create_engine(f"sqlite:///{db_path}", echo=echo, future=True)
        _SessionFactory = sessionmaker(bind=_engine, future=True, expire_on_commit=False)
    return _engine


def get_session_factory() -> sessionmaker:
    """Return the configured session factory (initializes the engine)."""

    if _SessionFactory is None:
        get_engine()
    assert _SessionFactory is not None
    return _SessionFactory


def get_session() -> Session:
    """Return a new :class:`~sqlalchemy.orm.Session`.

    Caller owns the session lifecycle (commit/rollback/close). Prefer using it
    as a context manager::

        with get_session() as session:
            upsert_opening(session, opening)
            session.commit()
    """

    return get_session_factory()()


def reset_engine() -> None:
    """Dispose and forget the cached engine (useful for tests that swap DBs)."""

    global _engine, _SessionFactory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionFactory = None


def init_db() -> Engine:
    """Create all tables if they do not already exist. Returns the engine."""

    engine = get_engine()
    Base.metadata.create_all(engine)
    return engine


@dataclass
class UpsertResult:
    """Outcome of an :func:`upsert_opening` call — enough to build a diff.

    Attributes:
        uid: Identity hash of the affected opening.
        is_new: ``True`` if the row did not previously exist.
        is_changed: ``True`` if a meaningful field changed on an existing row.
        changed_fields: Mapping ``field -> (old_value, new_value)`` for each
            meaningful field that changed (empty for brand-new rows).
        opening: The persisted :class:`~radar.models.Opening` instance.
    """

    uid: str
    is_new: bool
    is_changed: bool
    changed_fields: dict[str, tuple[Any, Any]] = field(default_factory=dict)
    opening: Optional[Opening] = None


def _coerce_to_dict(opening: Union[dict[str, Any], NormalizedOpening]) -> dict[str, Any]:
    """Accept either a normalized dict or a ``NormalizedOpening`` instance."""

    if isinstance(opening, NormalizedOpening):
        return opening.to_dict()
    return dict(opening)


def upsert_opening(
    session: Session,
    opening: Union[dict[str, Any], NormalizedOpening],
) -> UpsertResult:
    """Insert or update an opening keyed on ``uid``; return an :class:`UpsertResult`.

    Behavior:

    * ``uid`` is taken from the input if present, otherwise computed via
      :func:`radar.models.compute_uid` from ``source`` + ``employer_name`` +
      ``position_title`` + ``source_url``.
    * New rows get ``first_seen == last_seen == last_changed == now``.
    * Re-seen rows always bump ``last_seen``; ``last_changed`` bumps only when a
      field in :data:`MEANINGFUL_FIELDS` actually changes.
    * ``raw_json`` is always refreshed but does not by itself count as a change.

    The caller is responsible for committing the session.
    """

    data = _coerce_to_dict(opening)

    uid = data.get("uid") or compute_uid(
        data.get("source", ""),
        data.get("employer_name", ""),
        data.get("position_title", ""),
        data.get("source_url", ""),
    )
    now = _utcnow()

    existing = session.get(Opening, uid)

    if existing is None:
        row = Opening(
            uid=uid,
            employer_name=data.get("employer_name", ""),
            city=data.get("city"),
            county=data.get("county"),
            state=data.get("state"),
            position_title=data.get("position_title", ""),
            role_type=data.get("role_type") or DEFAULT_ROLE_TYPE,
            vacancies=data.get("vacancies"),
            status=data.get("status") or DEFAULT_STATUS,
            source=data.get("source", ""),
            source_url=data.get("source_url", ""),
            date_posted=data.get("date_posted"),
            application_deadline=data.get("application_deadline"),
            first_seen=now,
            last_seen=now,
            last_changed=now,
            raw_json=data.get("raw_json"),
        )
        session.add(row)
        return UpsertResult(uid=uid, is_new=True, is_changed=False, opening=row)

    # Existing row: detect meaningful changes before mutating.
    changed: dict[str, tuple[Any, Any]] = {}
    for name in MEANINGFUL_FIELDS:
        if name not in data:
            continue
        new_value = data[name]
        old_value = getattr(existing, name)
        if new_value != old_value:
            changed[name] = (old_value, new_value)

    # Apply all content fields that were supplied.
    for name in _CONTENT_FIELDS:
        if name in data:
            setattr(existing, name, data[name])

    existing.last_seen = now
    if changed:
        existing.last_changed = now

    return UpsertResult(
        uid=uid,
        is_new=False,
        is_changed=bool(changed),
        changed_fields=changed,
        opening=existing,
    )
