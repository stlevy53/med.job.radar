"""Unit tests for the derived EMT/Paramedic requirement classifier."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from radar.requirements import (
    EMT_REQUIRED,
    NOT_LISTED,
    PARAMEDIC_REQUIRED,
    classify_emt_requirement,
)


def test_title_based_emt():
    assert classify_emt_requirement("Firefighter/EMT", None) == EMT_REQUIRED
    assert classify_emt_requirement("Lateral Firefighter/EMT-B", "") == EMT_REQUIRED


def test_title_based_paramedic_takes_precedence():
    assert classify_emt_requirement("Firefighter/Paramedic", None) == PARAMEDIC_REQUIRED
    # A posting mentioning both should land in the higher (paramedic) bucket.
    assert (
        classify_emt_requirement("Entry Firefighter And Firefighter/Paramedic", None)
        == PARAMEDIC_REQUIRED
    )


def test_description_based_emt():
    raw = json.dumps({"requirements": "Must possess a current EMT certification."})
    assert classify_emt_requirement("Firefighter", raw) == EMT_REQUIRED
    # Works with an already-parsed dict too.
    assert (
        classify_emt_requirement(
            "Firefighter", {"desc": "National Registry EMT required at hire."}
        )
        == EMT_REQUIRED
    )


def test_description_based_paramedic():
    raw = json.dumps({"requirements": "Paramedic certification required."})
    assert classify_emt_requirement("Firefighter", raw) == PARAMEDIC_REQUIRED


def test_not_listed_fallback():
    assert classify_emt_requirement("Firefighter", None) == NOT_LISTED
    assert classify_emt_requirement("Entry Level Firefighter", "") == NOT_LISTED
    # Generic first-aid mention is not an EMT/Paramedic requirement.
    assert (
        classify_emt_requirement("Firefighter", {"desc": "First aid a plus."})
        == NOT_LISTED
    )


def test_malformed_raw_does_not_raise():
    # Not-JSON string is searched as plain text; no exception.
    assert classify_emt_requirement("Firefighter", "current EMT required") == EMT_REQUIRED
    assert classify_emt_requirement("Firefighter", "not json at all") == NOT_LISTED
    assert classify_emt_requirement("", None) == NOT_LISTED
