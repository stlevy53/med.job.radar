"""City -> county derivation and the King/Snohomish scope gate.

Most job sources give a city but no county. This module backfills the county
from the city and decides whether a posting is in scope: only King and
Snohomish county roles are kept (see :func:`in_scope`).

Deliberately dependency-light (stdlib only) and easy to extend: add a
``"city": "County"`` entry to :data:`WA_CITY_COUNTY` when a new city appears in
the scraped data. County names are stored *bare* (no ``" County"`` suffix);
:func:`canonical_county` adds the suffix so display/filtering are consistent.
"""

from __future__ import annotations

from typing import Optional

__all__ = [
    "IN_SCOPE_COUNTIES",
    "WA_CITY_COUNTY",
    "canonical_county",
    "county_for_city",
    "derive_county",
    "in_scope",
    "normalize_city",
]


#: The only counties this site covers. Stored bare (no " County" suffix).
IN_SCOPE_COUNTIES: frozenset[str] = frozenset({"King", "Snohomish"})

#: Bare county name for a given (lower-cased) city or unincorporated place.
#: Only King and Snohomish places are listed: a city that is not here is out
#: of scope by definition. Cities that straddle a line (Bothell) map to the
#: county holding most of the city; both are in scope either way.
WA_CITY_COUNTY: dict[str, str] = {
    # King
    "seattle": "King",
    "bellevue": "King",
    "kirkland": "King",
    "redmond": "King",
    "renton": "King",
    "kent": "King",
    "auburn": "King",
    "federal way": "King",
    "burien": "King",
    "tukwila": "King",
    "seatac": "King",
    "des moines": "King",
    "normandy park": "King",
    "shoreline": "King",
    "lake forest park": "King",
    "bothell": "King",
    "kenmore": "King",
    "woodinville": "King",
    "sammamish": "King",
    "issaquah": "King",
    "newcastle": "King",
    "mercer island": "King",
    "medina": "King",
    "clyde hill": "King",
    "maple valley": "King",
    "covington": "King",
    "black diamond": "King",
    "enumclaw": "King",
    "north bend": "King",
    "snoqualmie": "King",
    "fall city": "King",
    "duvall": "King",
    "carnation": "King",
    "skykomish": "King",
    "vashon": "King",
    "algona": "King",
    "pacific": "King",
    "white center": "King",
    "port of seattle": "King",
    # Snohomish
    "everett": "Snohomish",
    "lynnwood": "Snohomish",
    "edmonds": "Snohomish",
    "mountlake terrace": "Snohomish",
    "brier": "Snohomish",
    "woodway": "Snohomish",
    "mukilteo": "Snohomish",
    "mill creek": "Snohomish",
    "marysville": "Snohomish",
    "lake stevens": "Snohomish",
    "snohomish": "Snohomish",
    "monroe": "Snohomish",
    "arlington": "Snohomish",
    "stanwood": "Snohomish",
    "granite falls": "Snohomish",
    "sultan": "Snohomish",
    "gold bar": "Snohomish",
    "index": "Snohomish",
    "darrington": "Snohomish",
    "getchell": "Snohomish",
    "maltby": "Snohomish",
    "clearview": "Snohomish",
    "silvana": "Snohomish",
}


def _key(city: Optional[str]) -> str:
    """Normalize a city name to a lookup key (lower-cased, single-spaced)."""

    return " ".join((city or "").strip().lower().split())


def canonical_county(name: Optional[str]) -> Optional[str]:
    """Return a county in the canonical ``"<Name> County"`` form, or ``None``.

    Idempotent: both ``"King"`` and ``"King County"`` -> ``"King County"``. This
    keeps the dropdown option, the row's ``data-county`` attribute, and the
    combined Location column all agreeing on one spelling.
    """

    n = " ".join((name or "").strip().split())
    if not n:
        return None
    if n.lower().endswith("county"):
        n = n[: -len("county")].strip()
    return f"{n} County" if n else None


def county_for_city(city: Optional[str]) -> Optional[str]:
    """Return the bare county for a WA ``city`` via :data:`WA_CITY_COUNTY`."""

    return WA_CITY_COUNTY.get(_key(city))


def derive_county(city: Optional[str], county: Optional[str] = None) -> Optional[str]:
    """Return the canonical county for a row, deriving from ``city`` if needed.

    Prefers an explicitly-provided ``county`` (canonicalized); otherwise looks
    the ``city`` up in :data:`WA_CITY_COUNTY`. Returns ``None`` when neither
    yields a county.
    """

    if county and county.strip():
        return canonical_county(county)
    return canonical_county(county_for_city(city))


def in_scope(city: Optional[str], county: Optional[str] = None, state: Optional[str] = "WA") -> bool:
    """Return whether a posting is in King or Snohomish county, WA.

    An explicit county wins over the city lookup. A non-WA state is always out.
    A posting with neither a known city nor a county is out: we would rather
    miss an unlabeled posting than show one from Tacoma. The pipeline counts
    these drops so the city table can be grown from real data.
    """

    if state and state.strip().upper() not in {"WA", "WASHINGTON"}:
        return False
    canon = derive_county(city, county)
    if not canon:
        return False
    bare = canon[: -len(" County")]
    return bare in IN_SCOPE_COUNTIES


#: Neighborhoods and unincorporated places that job feeds (mostly Adzuna)
#: report in place of the city. Key: (lower-cased place, bare county or None).
#: A ``None`` county entry applies whatever the county.
NEIGHBORHOOD_CITY: dict[tuple[str, Optional[str]], str] = {
    ("international", None): "Seattle",
    ("international district", None): "Seattle",
    ("university", None): "Seattle",
    ("university district", None): "Seattle",
    ("pioneer square", None): "Seattle",
    ("capitol hill", None): "Seattle",
    ("first hill", None): "Seattle",
    ("ballard", None): "Seattle",
    ("fremont", None): "Seattle",
    ("northgate", None): "Seattle",
    ("south lake union", None): "Seattle",
    ("juanita", None): "Kirkland",
    ("totem lake", None): "Kirkland",
    ("crossroads", None): "Bellevue",
    ("factoria", None): "Bellevue",
    ("spring glen", None): "Renton",
    ("pinehurst", "Snohomish"): "Everett",
    ("pinehurst", "King"): "Seattle",
    ("silver firs", None): "Everett",
    ("mill creek east", None): "Mill Creek",
    ("alderwood manor", None): "Lynnwood",
}


def normalize_city(city: Optional[str], county: Optional[str] = None) -> Optional[str]:
    """Map a neighborhood to its city (``"Juanita"`` -> ``"Kirkland"``).

    Unknown names pass through unchanged. Mapping before dedupe lets the
    same job reported under a city and a neighborhood merge into one row.
    """

    if not city:
        return city
    key = " ".join(city.lower().split())
    bare = None
    if county:
        bare = canonical_county(county)
        bare = bare[: -len(" County")] if bare else None
    return NEIGHBORHOOD_CITY.get((key, bare)) or NEIGHBORHOOD_CITY.get((key, None)) or city
