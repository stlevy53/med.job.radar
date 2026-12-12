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


DAYFORCE_URLS = [
    "https://jobs.dayforcehcm.com/en-US/bloodworks/CANDIDATEPORTAL",
]


def deep() -> None:
    page = _Page(rate_limit=1.0, cache_ttl=0)
    s = page.session

    print("\n=== deep: Dayforce (Bloodworks) ===")
    for url in DAYFORCE_URLS:
        try:
            print(url, "robots ok:", page.can_fetch(url))
            resp = s.get(url, timeout=30, allow_redirects=True)
            html = resp.text
            print(f"  status={resp.status_code} final={resp.url[:120]} len={len(html)} "
                  f"posting_links={html.count('/Posting/View/')} jsonld={html.count('JobPosting')}")
            print("    __NEXT_DATA__:", html.count("__NEXT_DATA__"), "jobPostingId:", html.count("jobPostingId"),
                  "jobTitle:", html.count("jobTitle"), "JobReqId:", html.count("JobReqId"))
            for key in ("jobTitle", "postingTitle", "title", "Title"):
                titles = re.findall(r'"' + key + r'"\s*:\s*"([^"]{3,80})"', html)
                if titles:
                    print(f"    {key} samples:", titles[:10])
            for m in sorted(set(re.findall(r'(/api/[A-Za-z0-9/_{}\[\]-]+)', html)))[:15]:
                print("   ", m)
        except Exception as exc:  # noqa: BLE001
            print(f"  ERROR {type(exc).__name__}: {str(exc)[:150]}")

    print("\n=== deep: NEOGOV list endpoint ===")
    for slug in ("kingcounty",):
        url = "https://www.governmentjobs.com/careers/home/index"
        print(url, "robots ok:", page.can_fetch(url + "?agency=" + slug))
        try:
            resp = s.get(url, params={"agency": slug, "keywords": "EMT", "sort": "PostingDate", "isDescendingSort": "true"},
                         headers={"X-Requested-With": "XMLHttpRequest"}, timeout=20)
        except Exception as exc:  # noqa: BLE001
            print(f"  ERROR {type(exc).__name__}")
            continue
        html = resp.text
        print(f"  status={resp.status_code} len={len(html)} job_links={html.count('/jobs/')} "
              f"item-details={html.count('item-details-link')}")
        for m in re.findall(r'href="(/careers/[^"]*/jobs/[^"]+)"[^>]*>([^<]{1,80})<', html)[:6]:
            print("   ", m)



def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--discover", action="store_true")
    ap.add_argument("--deep", action="store_true")
    args = ap.parse_args()
    if args.deep:
        deep()
    run_sources()
    if args.discover:
        discover()


if __name__ == "__main__":
    main()
