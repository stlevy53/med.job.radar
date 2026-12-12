#!/usr/bin/env python
"""Live check of every source, for running on the GitHub runner.

    python scripts/probe_sources.py            # run each registered source
    python scripts/probe_sources.py --discover # also fingerprint careers pages

Prints counts, sample rows and errors only: never request headers, keys or
full responses. Read-only: writes nothing to the database.
"""

from __future__ import annotations

import argparse
import re
import sys
import traceback
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from radar import scrapers  # noqa: E402,F401  (registers sources)
from radar.locations import in_scope  # noqa: E402
from radar.scrapers.base import BaseScraper, get_scraper_classes  # noqa: E402

#: Public careers pages to fingerprint (which ATS does each employer use?).
DISCOVER = {
    "UW Medicine": "https://www.uwmedicine.org/jobs",
    "UW healthcare jobs": "https://www.washington.edu/jobs/healthcare-jobs",
    "Bloodworks Northwest": "https://bloodworksnw.org/careers",
    "King County (NEOGOV)": "https://www.governmentjobs.com/careers/kingcounty",
    "Snohomish County (NEOGOV)": "https://www.governmentjobs.com/careers/snohomish",
    "Providence": "https://www.providence.jobs/",
    "MultiCare": "https://careers.multicare.org/",
    "EvergreenHealth": "https://www.evergreenhealth.com/careers",
    "Overlake": "https://www.overlakehospital.org/careers",
    "Seattle Children's": "https://www.seattlechildrens.org/careers/",
    "Kaiser Permanente": "https://www.kaiserpermanentejobs.org/",
    "Virginia Mason Franciscan": "https://www.vmfh.org/careers",
    "Tri-Med Ambulance": "https://www.trimedambulance.com/",
    "AMR / GMR": "https://www.globalmedicalresponse.com/careers",
    "Labcorp": "https://careers.labcorp.com/",
    "Quest": "https://careers.questdiagnostics.com/",
}

ATS_RE = re.compile(
    r"""(
      [a-z0-9-]+\.wd\d+\.myworkdayjobs\.com/[^"'\s<>]*
    | myworkdayjobs\.com/[^"'\s<>]*
    | governmentjobs\.com/careers/[a-z0-9]+
    | [a-z0-9.]*dayforcehcm\.com/[^"'\s<>]*
    | (?:job-)?boards(?:-api)?\.greenhouse\.io/[a-z0-9]+
    | apply\.workable\.com/[a-z0-9-]+
    | [a-z0-9.-]*icims\.com[^"'\s<>]*
    | [a-z0-9.-]*(?:ultipro|ukg|paylocity|bamboohr|jobvite|smartrecruiters|taleo|oraclecloud|successfactors|recruiting\.adp|phenom)[a-z0-9.-]*\.(?:com|net)[^"'\s<>]*
    )""",
    re.IGNORECASE | re.VERBOSE,
)


class _Page(BaseScraper):
    name = "probe"

    def scrape(self):  # pragma: no cover - unused
        return []


def run_sources() -> None:
    for name, cls in sorted(get_scraper_classes().items()):
        print(f"\n=== source: {name} ===")
        try:
            items = cls(force_refresh=True).scrape()
        except Exception as exc:  # noqa: BLE001
            print(f"ERROR {type(exc).__name__}: {str(exc)[:300]}")
            traceback.print_exc(limit=2)
            continue
        inside = [i for i in items if in_scope(i.get("city"), i.get("county"), i.get("state") or "WA")]
        print(f"returned={len(items)} in_scope={len(inside)} out_of_scope={len(items) - len(inside)}")
        places = Counter(f"{i.get('city')}, {i.get('state')}" for i in items if i not in inside)
        if places:
            print("out-of-scope places:", dict(places.most_common(8)))
        for i in items[:12]:
            print(f"  - {i['position_title']} | {i['employer_name']} | {i.get('city')}, "
                  f"{i.get('state')} | {i.get('role_type')} | {i['source_url'][:90]}")
        import json as _json
        ma = [i for i in items if str(_json.loads(i.get("raw_json") or "{}").get("credential", "")).startswith("MA-EMT")]
        if ma:
            print(f"  MA-EMT rows ({len(ma)}):")
            for i in ma:
                cred = _json.loads(i["raw_json"]).get("credential")
                print(f"    * {i['position_title']} | {i['employer_name']} | {i.get('city')} | {cred}")


def discover() -> None:
    page = _Page(rate_limit=1.0, cache_ttl=0)
    for label, url in DISCOVER.items():
        print(f"\n=== discover: {label} ({url}) ===")
        try:
            resp = page.session.get(url, timeout=30, allow_redirects=True)
            print(f"status={resp.status_code} final={resp.url[:120]}")
            if not page.can_fetch(url):
                print("robots.txt disallows this page; not inspecting body")
                continue
            hits = sorted({m.group(1)[:140] for m in ATS_RE.finditer(resp.text)})
            print("ats links:", hits[:12] or "none found in HTML")
        except Exception as exc:  # noqa: BLE001
            print(f"ERROR {type(exc).__name__}: {str(exc)[:200]}")


DAYFORCE_URLS = [
    "https://jobs.dayforcehcm.com/en-US/bloodworks/CANDIDATEPORTAL",
]


def deep() -> None:
    """Show raw shapes for the two HTML-ish sources so parsers can be checked."""

    from radar.scrapers import dayforce, neogov

    page = _Page(rate_limit=2.0, cache_ttl=0)
    print("\n=== deep: GovernmentJobs /jobs (keyword=EMT, location=Seattle, WA, 25 mi) ===")
    try:
        text = page.fetch_text(neogov.SEARCH_URL,
                               params={"keyword": "EMT", "location": "Seattle, WA", "distance": 25,
                                       "isFiltered": "true", "page": 1},
                               headers={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json, text/html, */*"})
        html = neogov.unwrap(text)
        print(f"  raw_starts={text[:1]!r} len={len(text)} job-item={html.count('job-item')} "
              f"job-details-link={html.count('job-details-link')}")
        import json as _json
        try:
            data = _json.loads(text)
            print("  jobCount:", data.get("jobCount"), "isResultEmpty:", data.get("isResultEmpty"))
            for r in neogov.parse_results(text)[:8]:
                print("   ", r)
            print("  top-level keys:", {k: type(v).__name__ for k, v in data.items()})
            for k, v in data.items():
                if isinstance(v, str) and len(v) > 200:
                    print(f"  string key {k!r} head:", re.sub(r"\s+", " ", v[:600]))
                if isinstance(v, list) and v and isinstance(v[0], dict):
                    print(f"  list key {k!r} len={len(v)} item keys:", sorted(v[0].keys())[:30])
                    print("   sample:", {kk: v[0][kk] for kk in list(v[0])[:12]})
                if isinstance(v, dict):
                    print(f"  dict key {k!r} keys:", sorted(v.keys())[:30])
        except ValueError:
            print("  not JSON; head:", re.sub(r"\s+", " ", text[:600]))
        for r in neogov.parse_results(text)[:10]:
            print("   ", r)
    except Exception as exc:  # noqa: BLE001
        print(f"  ERROR {type(exc).__name__}: {str(exc)[:200]}")

    print("\n=== deep: Dayforce __NEXT_DATA__ (bloodworks) ===")
    try:
        html = page.get("https://jobs.dayforcehcm.com/en-US/bloodworks/CANDIDATEPORTAL")
        nd = dayforce.next_data(html) or {}
        print("  query keys:", [str((q.get("queryKey") or [""])[0]) for q in dayforce._queries(nd)])
        info = dayforce.site_info(nd)
        print("  site-info:", {k: info.get(k) for k in ("clientNamespace", "careerSiteXRefCode", "cultureCode", "jobBoardId")})
        emb = dayforce.embedded_postings(nd)
        print(f"  embedded postings: {len(emb)}", (sorted(emb[0].keys())[:25] if emb else ""))
    except Exception as exc:  # noqa: BLE001
        print(f"  ERROR {type(exc).__name__}: {str(exc)[:200]}")

def report_filtered_ma() -> None:
    from radar.scrapers._common import FILTERED_TITLES

    rows = [(k, v) for k, v in FILTERED_TITLES.items() if "MA" in k[1] or "medical assistant" in k[0].lower()]
    print(f"\n=== medical-assistant titles filtered out ({sum(v for _, v in rows)}) ===")
    for (title, reason), n in sorted(rows, key=lambda kv: -kv[1])[:40]:
        print(f"  {n:>3}  {title}  [{reason}]")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--discover", action="store_true")
    ap.add_argument("--deep", action="store_true")
    args = ap.parse_args()
    if args.deep:
        deep()
    run_sources()
    report_filtered_ma()
    if args.discover:
        discover()


if __name__ == "__main__":
    main()
