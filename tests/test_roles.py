"""Role classifier against hand-labeled real titles."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from radar.roles import classify, title_tracks

LABELED = yaml.safe_load((Path(__file__).parent / "fixtures" / "labeled_titles.yaml").read_text())


@pytest.mark.parametrize("case", LABELED, ids=[c["title"][:50] for c in LABELED])
def test_labeled_title(case):
    role = classify(case["title"], case.get("employer"))
    if case["show"]:
        assert role.shown, f"should show, got excluded={role.excluded!r} tracks={role.tracks}"
        assert list(role.tracks) == case["tracks"]
        assert role.credential == case["credential"]
    else:
        assert not role.shown
        expected = None if case["reason"] == "none" else case["reason"]
        assert role.excluded == expected


def test_labeled_set_is_big_enough():
    assert len(LABELED) >= 50
    assert sum(c["show"] for c in LABELED) >= 30


def test_title_tracks_hides_excluded():
    assert title_tracks("EMT Part Time") == ["emt"]
    assert title_tracks("Volunteer EMT") == []
    assert title_tracks("") == []
