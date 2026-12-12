"""Format stated pay from a source's raw payload for the dashboard.

Only pay the employer stated is shown. Adzuna estimates salaries for many
ads (``salary_is_predicted == "1"``); those are never shown, and Adzuna rows
saved before the flag was captured are treated as estimates.
"""

from __future__ import annotations

import json
from typing import Any, Optional

__all__ = ["format_pay", "pay_sort_key"]

_HOURLY = {"HOUR", "HOURLY", "PH", "PER HOUR"}
_YEARLY = {"YEAR", "YEARLY", "PA", "PER ANNUM", "ANNUAL"}


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f > 0 else None


def _fmt(lo: Optional[float], hi: Optional[float], period: str) -> Optional[str]:
    if lo is None and hi is None:
        return None
    lo, hi = lo or hi, hi or lo
    if period == "hr":
        one = lambda v: f"${v:,.2f}".replace(".00", "")
    else:
        one = lambda v: f"${v / 1000:,.0f}k" if v >= 1000 else f"${v:,.0f}"
    body = one(lo) if abs((hi or 0) - (lo or 0)) < 0.005 else f"{one(lo)}–{one(hi)}"
    return f"{body}/{period}"


def _period(code: Any, lo: Optional[float], hi: Optional[float]) -> str:
    c = str(code or "").strip().upper()
    if c in _HOURLY:
        return "hr"
    if c in _YEARLY:
        return "yr"
    return "hr" if (hi or lo or 0) < 200 else "yr"


def format_pay(source: Optional[str], raw_json: Any) -> Optional[str]:
    """Return e.g. ``"$24.50–$33.80/hr"`` or ``"$52k–$70k/yr"``, or None."""

    try:
        raw = json.loads(raw_json) if isinstance(raw_json, str) else (raw_json or {})
    except ValueError:
        return None
    if not isinstance(raw, dict):
        return None

    if source == "jsearch":
        sal = raw.get("salary") or []
        if len(sal) >= 2:
            lo, hi = _num(sal[0]), _num(sal[1])
            return _fmt(lo, hi, _period(sal[2] if len(sal) > 2 else None, lo, hi))
        return None

    if source == "adzuna":
        if str(raw.get("salary_predicted")) != "0":
            return None
        lo, hi = _num(raw.get("salary_min")), _num(raw.get("salary_max"))
        return _fmt(lo, hi, _period(None, lo, hi))

    if source == "usajobs":
        for p in raw.get("pay") or []:
            lo, hi = _num(p.get("MinimumRange")), _num(p.get("MaximumRange"))
            out = _fmt(lo, hi, _period(p.get("RateIntervalCode"), lo, hi))
            if out:
                return out
        return None

    return None


def pay_sort_key(display: Optional[str]) -> str:
    """Zero-padded hourly minimum for client-side sorting ("" when no pay).

    ``"$45k–$67k/yr"`` -> 45000 / 2080 hours -> ``"00021.63"``.
    """

    if not display:
        return ""
    import re

    m = re.match(r"\$([\d,.]+)(k?)", display)
    if not m:
        return ""
    value = float(m.group(1).replace(",", "")) * (1000 if m.group(2) else 1)
    if display.endswith("/yr"):
        value /= 2080
    return f"{value:08.2f}"
