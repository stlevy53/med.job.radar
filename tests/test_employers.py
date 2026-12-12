"""Guards on config/employers.yaml so a bad edit fails CI, not a scan."""

from __future__ import annotations

import pytest

from radar.employers import employers_for_ats, load_employers, search_keywords
from radar.normalize import canonicalize_employer_name


def test_seed_file_loads_and_validates():
    employers = load_employers()
    assert len(employers) >= 10
    assert {"emt", "phlebotomy"} <= {t for e in employers for t in e.tracks}


def test_seed_names_are_already_canonical():
    """Config names must survive canonicalization unchanged, or dedupe splits them."""

    for e in load_employers():
        assert canonicalize_employer_name(e.name) == e.name, e.name


def test_verified_entries_have_an_ats_id():
    for e in load_employers():
        if e.verified:
            assert e.ats and e.ats_id, e.name


def test_employers_for_ats_skips_missing_ids(tmp_path):
    cfg = tmp_path / "e.yaml"
    cfg.write_text(
        "employers:\n"
        "  - {name: A, kind: lab, tracks: [phlebotomy], ats: workday, ats_id: a.wd1/X}\n"
        "  - {name: B, kind: lab, tracks: [phlebotomy], ats: workday, ats_id: null}\n"
    )
    assert [e.name for e in employers_for_ats("workday", cfg)] == ["A"]


def test_seed_ats_ids_present_where_known():
    assert [e.name for e in employers_for_ats("greenhouse")] == ["Interpath Laboratory"]
    assert [e.name for e in employers_for_ats("workable")] == ["Northwest Ambulance"]
    assert {e.name for e in employers_for_ats("workday")} == {
        "Labcorp", "Overlake Medical Center", "UW Medicine"}


def test_search_keywords_cover_both_tracks():
    kw = search_keywords()
    assert kw["emt"] and kw["phlebotomy"]


def test_bad_ats_rejected(tmp_path):
    bad = tmp_path / "e.yaml"
    bad.write_text(
        "employers:\n  - name: X\n    kind: lab\n    tracks: [phlebotomy]\n    ats: taleo\n"
    )
    with pytest.raises(ValueError, match="ats"):
        load_employers(bad)
