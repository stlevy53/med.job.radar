"""Tests for employer-name canonicalization and cross-source dedupe."""

from __future__ import annotations

from datetime import date

import pytest

from radar.normalize import canonicalize_employer_name, normalize_and_dedupe


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("AMR", "American Medical Response"),
        ("Global Medical Response", "American Medical Response"),
        ("Bloodworks NW", "Bloodworks Northwest"),
        ("Interpath Laboratory, Inc.", "Interpath Laboratory"),
        ("NORTHWEST AMBULANCE LLC", "Northwest Ambulance"),
        ("tri med ambulance", "Tri-Med Ambulance"),
        ("EvergreenHealth", "EvergreenHealth"),  # intentional mixed case kept
        ("  Overlake   Medical  Center ", "Overlake Medical Center"),
        ("seattle children's", "Seattle Children's"),
    ],
)
def test_canonicalize_employer_name(raw, expected):
    assert canonicalize_employer_name(raw) == expected


def test_canonicalize_variants_collapse_equal():
    a = canonicalize_employer_name("Bloodworks NW")
    b = canonicalize_employer_name("bloodworks")
    assert a == b == "Bloodworks Northwest"


def _direct():
    """A posting from the employer's own hiring system (high priority)."""

    return {
        "source": "workable",
        "source_url": "https://apply.workable.com/nwa/j/123",
        "employer_name": "Northwest Ambulance",
        "position_title": "Emergency Medical Technician (EMT)",
        "city": "Mountlake Terrace",
        "county": None,
        "state": "WA",
        "role_type": "full_time",
        "vacancies": None,
        "status": "open",
        "date_posted": date(2026, 12, 1),
        "application_deadline": None,
        "raw_json": None,
    }


def _aggregated():
    """The same posting as seen through the Adzuna API (low priority)."""

    return {
        "source": "adzuna",
        "source_url": "https://www.adzuna.com/details/999",
        "employer_name": "Northwest Ambulance LLC",
        "position_title": "Emergency Medical Technician EMT",
        "city": "Mountlake Terrace",
        "county": "Snohomish",
        "state": "WA",
        "role_type": "full_time",
        "vacancies": 3,
        "status": "open",
        "date_posted": None,
        "application_deadline": date(2027, 1, 15),
        "raw_json": None,
    }


def test_dedupe_collapses_cross_source_duplicate():
    result = normalize_and_dedupe([_aggregated(), _direct()])
    assert len(result) == 1
    kept = result[0]
    # The employer's own feed wins over the aggregator; its URL is kept.
    assert kept["source"] == "workable"
    assert kept["source_url"] == "https://apply.workable.com/nwa/j/123"
    # Missing fields back-filled from the aggregator copy.
    assert kept["county"] == "Snohomish"
    assert kept["vacancies"] == 3
    assert kept["application_deadline"] == date(2027, 1, 15)
    # Direct-feed fields are retained.
    assert kept["date_posted"] == date(2026, 12, 1)


def test_dedupe_keeps_employer_name_canonical():
    result = normalize_and_dedupe([_aggregated(), _direct()])
    assert result[0]["employer_name"] == "Northwest Ambulance"


def test_different_role_type_not_merged():
    per_diem = _aggregated()
    per_diem["role_type"] = "per_diem"
    result = normalize_and_dedupe([_direct(), per_diem])
    assert len(result) == 2


def test_different_employer_not_merged():
    other = _aggregated()
    other["employer_name"] = "American Medical Response"
    result = normalize_and_dedupe([_direct(), other])
    assert len(result) == 2


def test_same_title_different_city_not_merged():
    """Large employers post one title at many sites; each site is its own job."""

    seattle = _direct()
    seattle.update(employer_name="Bloodworks Northwest",
                   position_title="Blood Collection Specialist, Associate",
                   city="Seattle", source="dayforce", source_url="https://d/1")
    lynnwood = dict(seattle, city="Lynnwood", source_url="https://d/2")
    result = normalize_and_dedupe([seattle, lynnwood])
    assert len(result) == 2


def test_priority_order_direct_feeds_over_aggregators():
    usaj = _direct()
    usaj.update(source="usajobs", source_url="https://usajobs/x", county=None)
    adz = _direct()
    adz.update(source="adzuna", source_url="https://adzuna/x", county="Snohomish")
    result = normalize_and_dedupe([adz, usaj])
    assert len(result) == 1
    assert result[0]["source"] == "usajobs"
    assert result[0]["county"] == "Snohomish"  # back-filled from adzuna


def test_schema_keys_unchanged():
    original = _direct()
    keys_before = set(original.keys())
    result = normalize_and_dedupe([original])
    assert set(result[0].keys()) == keys_before
