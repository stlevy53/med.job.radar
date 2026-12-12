"""Pipeline tests (app-layer worker).

Uses injected fake scrapers + an identity normalize function against a temp
SQLite DB so it does not depend on the concurrently-built scrapers/normalize
module. Covers NEW -> CHANGED detection across runs and closed-marking.
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from radar import pipeline
from radar.models import Opening, Status


class FakeScraper:
    """Minimal scraper stub returning a preset list of opening dicts."""

    def __init__(self, name: str, items: list[dict]):
        self.name = name
        self._items = items

    def scrape(self) -> list[dict]:
        return list(self._items)


def _identity_normalize(items: list[dict]) -> list[dict]:
    return list(items)


def _make_opening(deadline=None, status: str = "open", title: str = "Phlebotomist") -> dict:
    return {
        "source": "fake",
        "source_url": "https://example.com/fake/phlebotomist",
        "employer_name": "Test Lab",
        "position_title": title,
        "city": "Testville",
        "county": "King",
        "state": "WA",
        "role_type": "full_time",
        "vacancies": 2,
        "status": status,
        "date_posted": None,
        "application_deadline": deadline,
        "raw_json": None,
    }


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    import radar.db as db

    db_path = tmp_path / "radar.db"
    monkeypatch.setenv("RADAR_DB_PATH", str(db_path))
    db.reset_engine()
    db.init_db()
    yield db_path
    db.reset_engine()


def test_new_then_changed_detection(temp_db):
    opening = _make_opening(deadline=date(2026, 8, 1))

    # First run: brand-new opening.
    result1 = pipeline.run_scan(
        scrapers=[FakeScraper("fake", [opening])],
        normalize_fn=_identity_normalize,
        send_alerts=False,
    )
    assert result1.total_new == 1
    assert result1.total_changed == 0
    assert result1.total_scraped == 1
    assert result1.total_normalized == 1
    assert result1.scraper_counts == {"fake": 1}

    # Second run: same uid, changed application deadline -> CHANGED.
    changed = _make_opening(deadline=date(2026, 9, 1))
    result2 = pipeline.run_scan(
        scrapers=[FakeScraper("fake", [changed])],
        normalize_fn=_identity_normalize,
        send_alerts=False,
    )
    assert result2.total_new == 0
    assert result2.total_changed == 1
    change = result2.changed_openings[0]
    assert "application_deadline" in change.changed_fields
    old, new = change.changed_fields["application_deadline"]
    assert old == date(2026, 8, 1)
    assert new == date(2026, 9, 1)


def test_mark_closed_when_not_seen(temp_db):
    opening = _make_opening(deadline=date(2026, 8, 1))
    pipeline.run_scan(
        scrapers=[FakeScraper("fake", [opening])],
        normalize_fn=_identity_normalize,
        send_alerts=False,
    )

    # Next run: source scans successfully but returns nothing -> close stale.
    result = pipeline.run_scan(
        scrapers=[FakeScraper("fake", [])],
        normalize_fn=_identity_normalize,
        mark_closed=True,
        send_alerts=False,
    )
    assert result.total_closed == 1

    import radar.db as db

    session = db.get_session()
    try:
        rows = session.query(Opening).all()
        assert len(rows) == 1
        assert rows[0].status == Status.CLOSED.value
    finally:
        session.close()


def test_no_mark_closed_leaves_status(temp_db):
    opening = _make_opening(deadline=date(2026, 8, 1))
    pipeline.run_scan(
        scrapers=[FakeScraper("fake", [opening])],
        normalize_fn=_identity_normalize,
        send_alerts=False,
    )
    result = pipeline.run_scan(
        scrapers=[FakeScraper("fake", [])],
        normalize_fn=_identity_normalize,
        mark_closed=False,
        send_alerts=False,
    )
    assert result.total_closed == 0

    import radar.db as db

    session = db.get_session()
    try:
        assert session.query(Opening).one().status == "open"
    finally:
        session.close()


def test_failing_scraper_is_isolated(temp_db):
    class Boom:
        name = "boom"

        def scrape(self):
            raise RuntimeError("kaboom")

    good = FakeScraper("fake", [_make_opening()])
    result = pipeline.run_scan(
        scrapers=[Boom(), good],
        normalize_fn=_identity_normalize,
        send_alerts=False,
    )
    assert result.total_new == 1
    assert "boom" in result.scraper_errors
    assert "fake" in result.scraper_counts


def test_source_filter(temp_db):
    a = FakeScraper("alpha", [_make_opening(title="A")])
    b = FakeScraper("beta", [_make_opening(title="B")])
    result = pipeline.run_scan(
        sources=["alpha"],
        scrapers=[a, b],
        normalize_fn=_identity_normalize,
        send_alerts=False,
    )
    # Only the alpha scraper should have run.
    assert set(result.scraper_counts) == {"alpha"}
