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


UW_SITE_GUESSES = ["UWHires", "UW", "uw", "External", "UW_External", "UWMedicine", "UW_Medicine",
                   "UWCareers", "uw_careers", "UWJobs", "Careers"]
DAYFORCE_URLS = [
    "https://us241.dayforcehcm.com/CandidatePortal/en-US/bloodworks/",
    "https://usr58.dayforcehcm.com/CandidatePortal/en-US/bloodworks/",
    "https://jobs.dayforcehcm.com/en-US/bloodworks/CANDIDATEPORTAL",
]


def deep() -> None:
    page = _Page(rate_limit=1.0, cache_ttl=0)
    s = page.session

    print("\n=== deep: UW Workday site guesses ===")
    r = s.get("https://uw.wd5.myworkdayjobs.com/", timeout=30, allow_redirects=True)
    print(f"tenant root: status={r.status_code} final={r.url[:150]}")
    for site in UW_SITE_GUESSES:
        try:
            resp = s.post(f"https://uw.wd5.myworkdayjobs.com/wday/cxs/uw/{site}/jobs",
                          json={"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": "phlebotomist"},
                          headers={"Accept": "application/json"}, timeout=30)
            total = resp.json().get("total") if resp.ok else None
            print(f"  {site}: status={resp.status_code} total={total}")
        except Exception as exc:  # noqa: BLE001
            print(f"  {site}: ERROR {type(exc).__name__}")

    print("\n=== deep: Workday robots + Labcorp suffix ===")
    for host in ("https://labcorp.wd1.myworkdayjobs.com", "https://overlakemedicalcenter.wd5.myworkdayjobs.com"):
        print(host, "robots allows cxs:", page.can_fetch(host + "/wday/cxs/x/y/jobs"))
    for text in ("phlebotomist", "phlebotomist Washington", "phlebotomist WA", "phlebotomist Seattle"):
        resp = s.post("https://labcorp.wd1.myworkdayjobs.com/wday/cxs/labcorp/External/jobs",
                      json={"appliedFacets": {}, "limit": 5, "offset": 0, "searchText": text},
                      headers={"Accept": "application/json"}, timeout=30)
        data = resp.json() if resp.ok else {}
        locs = [j.get("locationsText") for j in data.get("jobPostings", [])]
        print(f"  {text!r}: status={resp.status_code} total={data.get('total')} sample_locs={locs}")

    print("\n=== deep: NEOGOV keyword page shape ===")
    for slug in ("kingcounty", "snohomish"):
        url = f"https://www.governmentjobs.com/careers/{slug}?keywords=EMT"
        print(url, "robots ok:", page.can_fetch(url))
        resp = s.get(url, timeout=30)
        html = resp.text
        print(f"  status={resp.status_code} len={len(html)} jsonld={html.count('JobPosting')} "
              f"job_links={html.count('/jobs/')} item-details={html.count('item-details-link')}")
        idx = html.find('/careers/' + slug + '/jobs/')
        print("  first job link context:", re.sub(r"\s+", " ", html[max(0, idx - 200): idx + 200])[:400] if idx >= 0 else "none")

    print("\n=== deep: Dayforce (Bloodworks) ===")
    for url in DAYFORCE_URLS:
        try:
            print(url, "robots ok:", page.can_fetch(url))
            resp = s.get(url, timeout=30, allow_redirects=True)
            html = resp.text
            print(f"  status={resp.status_code} final={resp.url[:120]} len={len(html)} "
                  f"posting_links={html.count('/Posting/View/')} jsonld={html.count('JobPosting')}")
            for m in sorted(set(re.findall(r'(?:/api/[A-Za-z0-9/_-]+|/Posting/View/\d+)', html)))[:10]:
                print("   ", m)
        except Exception as exc:  # noqa: BLE001
            print(f"  ERROR {type(exc).__name__}: {str(exc)[:150]}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--discover", action="store_true")
    ap.add_argument("--deep", action="store_true")
    args = ap.parse_args()
    run_sources()
    if args.discover:
        discover()
    if args.deep:
        deep()


if __name__ == "__main__":
    main()
