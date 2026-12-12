"""Flask dashboard for Med Job Radar.

A single, dependency-light page: server-rendered Jinja table of current
openings with client-side (vanilla JS) filtering/sorting so it works offline
with no CDN. :func:`create_app` returns a configured app; the ``/api/openings``
JSON endpoint backs the same data for scripting.

Derived flags (computed here, not stored):

* ``is_new`` — ``first_seen`` within the last :data:`NEW_WINDOW_DAYS` days.
* ``closing_soon`` — nearest deadline (application or testing) falls within the
  next :data:`CLOSING_SOON_DAYS` days.
* ``nearest_deadline`` — the sooner of the two deadlines (used for sorting).
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Optional

from flask import Flask, jsonify, render_template, request

from ..db import get_session
from ..locations import derive_county
from ..locations import normalize_city
from ..models import ROLE_TYPE_LABELS, Opening
from ..indeed import indeed_searches
from ..pay import format_pay, pay_sort_key
from ..roles import TRACK_LABELS, classify

NEW_WINDOW_DAYS = 7
CLOSING_SOON_DAYS = 14

FILTER_FIELDS = ("track", "credential", "role_type", "county", "source")

#: Fixed display order for the Track and Credential filters.
TRACK_ORDER = ("emt", "phlebotomy", "both")
CREDENTIAL_ORDER = (
    "EMT", "EMT or EMR", "MA-EMT", "MA-EMT (check setting)",
    "MA-P", "EMT + MA-P", "Will train", "None listed",
)


def _utcnow() -> datetime:
    """Naive UTC timestamp, matching how radar.db stores tracking times."""

    return datetime.now(timezone.utc).replace(tzinfo=None)


def _nearest_deadline(opening: dict[str, Any]) -> Optional[date]:
    """Return the application deadline as a ``date``, or ``None``.

    Kept as a helper (rather than inlined) so a second deadline type can be
    added later without touching the template.
    """

    d = opening.get("application_deadline")
    return d if isinstance(d, date) else None


def _format_location(opening: dict[str, Any]) -> str:
    """Combine city / county / state into one readable string.

    e.g. ``"Kirkland, King County, WA"``. Missing pieces are skipped so a
    posting with only a county still renders cleanly.
    """

    parts: list[str] = []
    city = (opening.get("city") or "").strip()
    county = (opening.get("county") or "").strip()
    state = (opening.get("state") or "").strip()
    if city:
        parts.append(city)
    if county:
        parts.append(county if county.lower().endswith("county") else f"{county} County")
    if state:
        parts.append(state)
    return ", ".join(parts)


def _annotate(openings: list[dict[str, Any]], today: Optional[date] = None) -> list[dict[str, Any]]:
    """Add ``is_new`` / ``closing_soon`` / ``nearest_deadline`` to each row."""

    today = today or date.today()
    now = _utcnow()
    annotated: list[dict[str, Any]] = []
    for op in openings:
        row = dict(op)
        first_seen = op.get("first_seen")
        row["is_new"] = bool(
            isinstance(first_seen, datetime)
            and (now - first_seen).days <= NEW_WINDOW_DAYS
        )
        nearest = _nearest_deadline(op)
        row["nearest_deadline"] = nearest
        # "Date Closing" column mirrors the nearest deadline.
        row["date_closing"] = nearest
        row["closing_soon"] = bool(
            nearest is not None and 0 <= (nearest - today).days <= CLOSING_SOON_DAYS
        )
        # Backfill the county from the city when the source omitted it (NTN/PST
        # leave it blank), and canonicalize it to "<Name> County" so the filter
        # dropdown, the row's data-county attribute, and the Location column all
        # agree. This makes every county actually represented selectable.
        row["county"] = derive_county(op.get("city"), op.get("county"))
        row["city"] = normalize_city(op.get("city"), row["county"])
        # Role classifier runs at render too, so rule changes re-check every
        # stored posting without a DB migration. Excluded rows are dropped in
        # _load_openings.
        role = classify(op.get("position_title"), op.get("employer_name"))
        row["role_shown"] = role.shown
        row["role_excluded"] = role.excluded
        row["track"] = role.track_key
        row["track_label"] = TRACK_LABELS.get(role.track_key or "", "")
        row["credential"] = role.credential
        # "Location" column: readable city/county/state combination.
        row["location"] = _format_location(row)
        # Pay only when the employer stated it (never Adzuna estimates).
        row["pay"] = format_pay(op.get("source"), op.get("raw_json"))
        row["pay_sort"] = pay_sort_key(row["pay"])
        # "Date Opened" column: prefer date_posted, fall back to first_seen.
        date_posted = op.get("date_posted")
        if isinstance(date_posted, date):
            row["date_opened"] = date_posted
            row["date_opened_is_fallback"] = False
        elif isinstance(first_seen, datetime):
            row["date_opened"] = first_seen.date()
            row["date_opened_is_fallback"] = True
        else:
            row["date_opened"] = None
            row["date_opened_is_fallback"] = False
        annotated.append(row)
    return annotated


def _sort_by_deadline(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort by nearest deadline ascending; rows without a deadline sort last."""

    return sorted(
        rows,
        key=lambda r: (r.get("nearest_deadline") is None, r.get("nearest_deadline") or date.max),
    )


def _drop_past_closed(
    rows: list[dict[str, Any]], today: Optional[date] = None
) -> list[dict[str, Any]]:
    """Remove openings whose nearest deadline has already passed.

    An opening is dropped only when it has a concrete deadline that is strictly
    before ``today``. Rows with no deadline (continuous / open-until-filled
    postings) and rows closing today or later are kept.
    """

    today = today or date.today()
    kept: list[dict[str, Any]] = []
    for row in rows:
        nearest = row.get("nearest_deadline")
        if isinstance(nearest, date) and nearest < today:
            continue
        kept.append(row)
    return kept


def _load_openings() -> list[dict[str, Any]]:
    """Read all openings from the DB as annotated, deadline-sorted dicts.

    Openings whose deadline has already passed are excluded so the dashboard
    only ever shows opportunities a candidate can still apply to.
    """

    session = get_session()
    try:
        rows = [row.to_dict() for row in session.query(Opening).all()]
    finally:
        session.close()
    # Closed postings can't be applied to; with the DB now persisted between
    # runs they would pile up, so the dashboard and API leave them out.
    shown = [
        r for r in _annotate(rows)
        if r.get("role_shown") and (r.get("status") or "").lower() != "closed"
    ]
    return _sort_by_deadline(_drop_past_closed(shown))


def _jsonable(op: dict[str, Any]) -> dict[str, Any]:
    """Convert date/datetime values to ISO strings for JSON output."""

    out: dict[str, Any] = {}
    for key, value in op.items():
        if isinstance(value, (date, datetime)):
            out[key] = value.isoformat()
        else:
            out[key] = value
    return out


def _distinct(openings: list[dict[str, Any]], field: str) -> list[str]:
    """Return the sorted distinct non-empty values of ``field``."""

    values = {op.get(field) for op in openings if op.get(field)}
    return sorted(str(v) for v in values)


def _apply_filters(openings: list[dict[str, Any]], args: Any) -> list[dict[str, Any]]:
    """Filter openings by query params (used by the JSON API)."""

    rows = openings
    for field in FILTER_FIELDS:
        wanted = args.get(field)
        if wanted:
            rows = [r for r in rows if str(r.get(field) or "") == wanted]
    query = (args.get("q") or "").strip().lower()
    if query:
        rows = [
            r
            for r in rows
            if query
            in " ".join(
                str(r.get(k) or "")
                for k in ("employer_name", "position_title", "city", "county", "state")
            ).lower()
        ]
    if args.get("closing_soon") in {"1", "true", "yes"}:
        rows = [r for r in rows if r.get("closing_soon")]
    if args.get("new") in {"1", "true", "yes"}:
        rows = [r for r in rows if r.get("is_new")]
    return rows


def create_app(config: Optional[dict[str, Any]] = None) -> Flask:
    """Application factory: return a configured Flask app."""

    app = Flask(__name__)
    if config:
        app.config.update(config)

    @app.route("/")
    def index():  # type: ignore[unused-ignore]
        openings = _load_openings()
        filters: dict[str, list[str]] = {}
        for field in FILTER_FIELDS:
            values = _distinct(openings, field)
            if field == "track":
                values = [v for v in TRACK_ORDER if v in values]
            elif field == "credential":
                values = [v for v in CREDENTIAL_ORDER if v in values] + sorted(
                    v for v in values if v not in CREDENTIAL_ORDER)
            filters[field] = values
        return render_template(
            "index.html",
            openings=openings,
            filters=filters,
            filter_labels={**ROLE_TYPE_LABELS, **TRACK_LABELS},
            filter_titles={
                "track": "Track",
                "credential": "Credential",
                "role_type": "Employment Type",
            },
            indeed_searches=indeed_searches(),
            new_window_days=NEW_WINDOW_DAYS,
            closing_soon_days=CLOSING_SOON_DAYS,
            generated_at=_utcnow(),
        )

    @app.route("/api/openings")
    def api_openings():  # type: ignore[unused-ignore]
        openings = _apply_filters(_load_openings(), request.args)
        return jsonify(
            {
                "count": len(openings),
                "openings": [_jsonable(op) for op in openings],
            }
        )

    @app.route("/healthz")
    def healthz():  # type: ignore[unused-ignore]
        return jsonify({"status": "ok"})

    return app
