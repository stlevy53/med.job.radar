"""Tests for the King/Snohomish scope gate and employment-type classifier."""

from __future__ import annotations

import pytest

from radar import pipeline
from radar.locations import in_scope
from radar.scrapers._parsing import classify_role_type


# --------------------------------------------------------------------------- #
# in_scope
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "city, county, state, expected",
    [
        ("Seattle", None, "WA", True),
        ("Lynnwood", None, "WA", True),
        ("mountlake  terrace", None, "WA", True),  # case/space tolerant
        (None, "King County", "WA", True),
        (None, "Snohomish", "WA", True),
        ("Tacoma", None, "WA", False),  # Pierce
        ("Bellingham", None, "WA", False),  # Whatcom
        (None, "Pierce County", "WA", False),
        ("Seattle", None, "OR", False),  # wrong state
        (None, None, "WA", False),  # no location -> out
        ("Remote", None, "WA", False),
    ],
)
def test_in_scope(city, county, state, expected):
    assert in_scope(city, county, state) is expected


# --------------------------------------------------------------------------- #
# Pipeline gate
# --------------------------------------------------------------------------- #
class _Fake:
    name = "fake"

    def __init__(self, items):
        self._items = items

    def scrape(self):
        return list(self._items)


def _job(city, county=None, n=0):
    return {
        "source": "fake",
        "source_url": f"https://example.com/{city}/{n}",
        "employer_name": "Test Employer",
        "position_title": f"Phlebotomist {n}",
        "city": city,
        "county": county,
        "state": "WA",
        "role_type": "full_time",
        "status": "open",
    }


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    import radar.db as db

    monkeypatch.setenv("RADAR_DB_PATH", str(tmp_path / "radar.db"))
    db.reset_engine()
    db.init_db()
    yield
    db.reset_engine()


def test_pipeline_drops_out_of_area_and_tallies(temp_db):
    items = [_job("Everett", n=1), _job("Kent", n=2), _job("Tacoma", n=3),
             _job("Tacoma", n=4), _job(None, n=5)]
    result = pipeline.run_scan(
        scrapers=[_Fake(items)], normalize_fn=lambda x: list(x), send_alerts=False
    )
    assert result.total_scraped == 5
    assert result.total_out_of_scope == 3
    assert result.total_new == 2
    assert result.out_of_scope_places["Tacoma, WA"] == 2
    assert result.out_of_scope_places["WA"] == 1
    assert "out_of_scope=3" in result.summary_line()


def test_pipeline_backfills_county(temp_db):
    result = pipeline.run_scan(
        scrapers=[_Fake([_job("Everett", n=1)])],
        normalize_fn=lambda x: list(x),
        send_alerts=False,
    )
    assert result.new_openings[0]["county"] == "Snohomish"


# --------------------------------------------------------------------------- #
# classify_role_type
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "texts, expected",
    [
        (("EMT - Per Diem",), "per_diem"),
        (("Phlebotomist PRN",), "per_diem"),
        (("Patient Service Technician", "Full time"), "full_time"),
        (("ED Tech", "0.6 FTE"), "part_time"),
        (("Phlebotomist", "Part-Time"), "part_time"),
        (("Seasonal Event Medic",), "temporary"),
        # "Float" alone is a location pool at Bloodworks, not a schedule.
        (("Blood Collection Specialist, Associate Float",), "other"),
        (("Lab Assistant",), "other"),
    ],
)
def test_classify_role_type(texts, expected):
    assert classify_role_type(*texts) == expected
