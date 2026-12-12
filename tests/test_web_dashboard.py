"""Dashboard tests (app-layer worker).

Seeds a temp DB with a couple of openings and exercises the Flask test client:
``/`` renders with NEW / closing-soon markers, and ``/api/openings`` returns
JSON that respects filters.
"""

from __future__ import annotations

import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from radar.web import create_app


@pytest.fixture
def seeded_app(tmp_path, monkeypatch):
    import radar.db as db
    from radar.models import Opening

    db_path = tmp_path / "radar.db"
    monkeypatch.setenv("RADAR_DB_PATH", str(db_path))
    db.reset_engine()
    db.init_db()

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    soon = date.today() + timedelta(days=5)
    posted = date.today() - timedelta(days=3)

    session = db.get_session()
    try:
        session.add(
            Opening(
                uid="u1",
                employer_name="Alpha Fire Dept",
                position_title="EMT Part Time",
                role_type="full_time",
                status="open",
                source="public_safety_testing",
                source_url="https://example.com/alpha",
                city="Seattle",
                county="King",
                state="WA",
                date_posted=posted,
                application_deadline=soon,
                first_seen=now,
                last_seen=now,
                last_changed=now,
            )
        )
        session.add(
            Opening(
                uid="u2",
                employer_name="Beta Fire Dept",
                position_title="Phlebotomist PRN",
                role_type="per_diem",
                status="continuous",
                source="national_testing_network",
                source_url="https://example.com/beta",
                city="Tacoma",
                county="Pierce",
                state="WA",
                first_seen=now - timedelta(days=30),
                last_seen=now,
                last_changed=now,
            )
        )
        session.commit()
    finally:
        session.close()

    app = create_app()
    app.config.update(TESTING=True)
    yield app
    db.reset_engine()


def test_index_renders_with_badges(seeded_app):
    client = seeded_app.test_client()
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "Alpha Fire Dept" in html
    assert "Beta Fire Dept" in html
    # Alpha was first-seen now -> NEW badge; deadline in 5 days -> closing soon.
    assert "NEW" in html
    assert "Closing soon" in html
    # Application URL renders as an anchor to source_url opening in a new tab.
    assert 'href="https://example.com/alpha"' in html
    assert 'target="_blank"' in html
    assert "Apply" in html


def test_index_renders_new_columns(seeded_app):
    client = seeded_app.test_client()
    html = client.get("/").get_data(as_text=True)
    # New column headers.
    for header in ("Employer", "Location", "Position", "Track", "Credential",
                   "Pay", "Apply", "Posted", "Closing"):
        assert f">{header}</th>" in html
    # Combined location string.
    assert "Seattle, King County, WA" in html
    assert "Tacoma, Pierce County, WA" in html


def test_api_returns_all(seeded_app):
    client = seeded_app.test_client()
    resp = client.get("/api/openings")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["count"] == 2
    depts = {op["employer_name"] for op in data["openings"]}
    assert depts == {"Alpha Fire Dept", "Beta Fire Dept"}


def test_api_derived_fields(seeded_app):
    client = seeded_app.test_client()
    data = client.get("/api/openings").get_json()
    by_dept = {op["employer_name"]: op for op in data["openings"]}

    alpha = by_dept["Alpha Fire Dept"]
    assert alpha["location"] == "Seattle, King County, WA"
    # Alpha has date_posted -> used directly (not a fallback).
    assert alpha["date_opened"] == (date.today() - timedelta(days=3)).isoformat()
    assert alpha["date_opened_is_fallback"] is False
    # Date Closing mirrors the nearest deadline.
    assert alpha["date_closing"] == (date.today() + timedelta(days=5)).isoformat()

    beta = by_dept["Beta Fire Dept"]
    # Beta has no date_posted -> falls back to first_seen's date.
    assert beta["date_opened_is_fallback"] is True
    assert beta["date_opened"] is not None
    # Beta has no deadline -> Date Closing is null.
    assert beta["date_closing"] is None


def test_api_default_sort_by_date_closing(seeded_app):
    client = seeded_app.test_client()
    data = client.get("/api/openings").get_json()
    # Default order: nearest deadline first, rows without a deadline last.
    depts = [op["employer_name"] for op in data["openings"]]
    assert depts == ["Alpha Fire Dept", "Beta Fire Dept"]


def test_closed_postings_are_hidden(seeded_app):
    from radar import db
    from radar.models import Opening

    session = db.get_session()
    try:
        row = session.query(Opening).filter_by(employer_name="Beta Fire Dept").one()
        row.status = "closed"
        session.commit()
    finally:
        session.close()
    data = seeded_app.test_client().get("/api/openings").get_json()
    assert [o["employer_name"] for o in data["openings"]] == ["Alpha Fire Dept"]


def test_indeed_buttons_render(seeded_app):
    html = seeded_app.test_client().get("/").get_data(as_text=True)
    assert "Also search Indeed" in html
    assert "EMT jobs near Seattle" in html and "Phlebotomy jobs near Everett" in html
    assert "https://www.indeed.com/jobs?q=" in html
    assert "-paramedic" not in html  # exclusions make Indeed return nothing


def test_new_columns_render(seeded_app):
    html = seeded_app.test_client().get("/").get_data(as_text=True)
    for header in ("Track", "Credential", "Pay", "Posted", "Closing"):
        assert f">{header}</th>" in html
    assert "EMT Requirement" not in html


def test_api_closing_soon_filter(seeded_app):
    client = seeded_app.test_client()
    resp = client.get("/api/openings?closing_soon=1")
    data = resp.get_json()
    assert data["count"] == 1
    assert data["openings"][0]["employer_name"] == "Alpha Fire Dept"


@pytest.fixture
def emt_seeded_app(tmp_path, monkeypatch):
    import radar.db as db
    from radar.models import Opening

    db_path = tmp_path / "radar_emt.db"
    monkeypatch.setenv("RADAR_DB_PATH", str(db_path))
    db.reset_engine()
    db.init_db()

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    session = db.get_session()
    try:
        titles = [
            ("e1", "EMT Part Time"),
            ("e2", "Phlebotomy Trainee"),
            ("e3", "Volunteer EMT"),
            ("e4", "Registered Nurse - Emergency"),
            ("e5", "Lab Assistant"),
        ]
        for uid, title in titles:
            session.add(
                Opening(
                    uid=uid,
                    employer_name=f"Dept {uid}",
                    position_title=title,
                    role_type="full_time",
                    status="open",
                    source="public_safety_testing",
                    source_url=f"https://example.com/{uid}",
                    state="WA",
                    first_seen=now,
                    last_seen=now,
                    last_changed=now,
                )
            )
        session.commit()
    finally:
        session.close()

    app = create_app()
    app.config.update(TESTING=True)
    yield app
    db.reset_engine()


def test_excluded_and_off_track_roles_are_hidden(emt_seeded_app):
    data = emt_seeded_app.test_client().get("/api/openings").get_json()
    titles = {o["position_title"] for o in data["openings"]}
    assert titles == {"EMT Part Time", "Phlebotomy Trainee", "Lab Assistant"}
    html = emt_seeded_app.test_client().get("/").get_data(as_text=True)
    assert "Volunteer EMT" not in html and "Registered Nurse" not in html


def test_api_exposes_track_and_credential(emt_seeded_app):
    data = emt_seeded_app.test_client().get("/api/openings").get_json()
    by = {o["position_title"]: o for o in data["openings"]}
    assert (by["EMT Part Time"]["track"], by["EMT Part Time"]["credential"]) == ("emt", "EMT")
    assert (by["Phlebotomy Trainee"]["track"], by["Phlebotomy Trainee"]["credential"]) == ("phlebotomy", "Will train")
    assert by["Lab Assistant"]["credential"] == "None listed"
    assert by["EMT Part Time"]["track_label"] == "EMT"


@pytest.fixture
def county_seeded_app(tmp_path, monkeypatch):
    """Seed rows whose source left ``county`` NULL (most job feeds do).

    Cities: Everett and Mill Creek (Snohomish), Kent (King). Bothell straddles
    the line; it maps to King, which is in scope either way.
    """

    import radar.db as db
    from radar.models import Opening

    db_path = tmp_path / "radar_county.db"
    monkeypatch.setenv("RADAR_DB_PATH", str(db_path))
    db.reset_engine()
    db.init_db()

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    rows = [
        ("c1", "Providence Swedish", "Everett", "workday"),
        ("c2", "Tri-Med Ambulance", "Kent", "adzuna"),
        ("c3", "Bloodworks Northwest", "Mill Creek", "dayforce"),
    ]
    session = db.get_session()
    try:
        for uid, dept, city, source in rows:
            session.add(
                Opening(
                    uid=uid,
                    employer_name=dept,
                    position_title="EMT Part Time",
                    role_type="full_time",
                    status="open",
                    source=source,
                    source_url=f"https://example.com/{uid}",
                    city=city,
                    county=None,  # the bug: source omitted county
                    state="WA",
                    first_seen=now,
                    last_seen=now,
                    last_changed=now,
                )
            )
        session.commit()
    finally:
        session.close()

    app = create_app()
    app.config.update(TESTING=True)
    yield app
    db.reset_engine()


def test_county_dropdown_includes_derived_counties(county_seeded_app):
    """Counties derived from the city (source omitted county) are selectable."""

    html = county_seeded_app.test_client().get("/").get_data(as_text=True)
    assert 'data-filter="county"' in html
    # Every county actually represented shows up as a dropdown option, even
    # though the DB stored county=NULL for these rows.
    assert '<option value="Snohomish County">' in html
    assert '<option value="King County">' in html
    # And rows carry the derived county so client-side filtering can match.
    assert 'data-county="Snohomish County"' in html
    assert 'data-county="King County"' in html
    # Location column reads well with the backfilled county.
    assert "Everett, Snohomish County, WA" in html
    assert "Kent, King County, WA" in html


def test_api_filters_by_derived_county(county_seeded_app):
    client = county_seeded_app.test_client()

    snoho = client.get("/api/openings?county=Snohomish+County").get_json()
    assert snoho["count"] == 2
    assert {op["city"] for op in snoho["openings"]} == {"Everett", "Mill Creek"}
    assert all(op["county"] == "Snohomish County" for op in snoho["openings"])

    king = client.get("/api/openings?county=King+County").get_json()
    assert king["count"] == 1
    assert king["openings"][0]["employer_name"] == "Tri-Med Ambulance"


@pytest.fixture
def closed_seeded_app(tmp_path, monkeypatch):
    """Seed one past-deadline, one closing-today, and one no-deadline opening."""

    import radar.db as db
    from radar.models import Opening

    db_path = tmp_path / "radar_closed.db"
    monkeypatch.setenv("RADAR_DB_PATH", str(db_path))
    db.reset_engine()
    db.init_db()

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    past = date.today() - timedelta(days=1)
    today = date.today()

    rows = [
        ("p1", "Past Fire Dept", "application", past),
        ("t1", "Today Fire Dept", "application", today),
        ("n1", "Open Fire Dept", None, None),
    ]
    session = db.get_session()
    try:
        for uid, dept, _kind, deadline in rows:
            session.add(
                Opening(
                    uid=uid,
                    employer_name=dept,
                    position_title="EMT Part Time",
                    role_type="full_time",
                    status="open",
                    source="public_safety_testing",
                    source_url=f"https://example.com/{uid}",
                    city="Seattle",
                    county="King",
                    state="WA",
                    application_deadline=deadline,
                    first_seen=now,
                    last_seen=now,
                    last_changed=now,
                )
            )
        session.commit()
    finally:
        session.close()

    app = create_app()
    app.config.update(TESTING=True)
    yield app
    db.reset_engine()


def test_past_closed_excluded_from_api(closed_seeded_app):
    client = closed_seeded_app.test_client()
    data = client.get("/api/openings").get_json()
    depts = {op["employer_name"] for op in data["openings"]}
    # Yesterday's deadline is dropped; closing-today and no-deadline are kept.
    assert "Past Fire Dept" not in depts
    assert depts == {"Today Fire Dept", "Open Fire Dept"}
    assert data["count"] == 2


def test_past_closed_excluded_from_index(closed_seeded_app):
    html = closed_seeded_app.test_client().get("/").get_data(as_text=True)
    assert "Past Fire Dept" not in html
    assert "Today Fire Dept" in html
    assert "Open Fire Dept" in html


def test_healthz(seeded_app):
    client = seeded_app.test_client()
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.get_json()["status"] == "ok"
