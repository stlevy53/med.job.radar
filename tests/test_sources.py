"""Phase 2 source adapters, exercised against canned API responses.

Response shapes follow each provider's documentation; live verification
happens on the GitHub runner (see scripts/probe_sources.py).
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from radar.scrapers.adzuna import AdzunaScraper, _queries
from radar.scrapers.greenhouse import GreenhouseScraper
from radar.scrapers.jsearch import JSearchScraper
from radar.scrapers.usajobs import USAJobsScraper
from radar.scrapers.neogov import NeogovScraper
from radar.scrapers.workable import WorkableScraper
from radar.scrapers.workday import (
    WorkdayScraper,
    location_from_path,
    parse_ats_id,
    posted_on_to_date,
)


# --------------------------------------------------------------------------- #
# Fake HTTP session
# --------------------------------------------------------------------------- #
class _Resp:
    def __init__(self, body, status=200):
        self.status_code = status
        self.text = body if isinstance(body, str) else json.dumps(body)

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(f"{self.status_code}")


class FakeSession:
    """Routes by URL substring; records every call."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def request(self, method, url, params=None, headers=None, json=None, timeout=None):
        self.calls.append({"method": method, "url": url, "params": params or {}, "headers": headers or {}})
        for key, body in self.routes.items():
            if key in url:
                return _Resp(body(params or {}) if callable(body) else body)
        return _Resp({}, 404)

    def get(self, url, timeout=None):  # robots.txt lookups
        return _Resp("", 404)


def _make(cls, routes, tmp_path):
    session = FakeSession(routes)
    return cls(session=session, rate_limit=0, cache_dir=tmp_path), session


@pytest.fixture(autouse=True)
def _no_keys(monkeypatch):
    for k in ("USAJOBS_API_KEY", "USAJOBS_USER_AGENT", "ADZUNA_APP_ID", "ADZUNA_APP_KEY", "JSEARCH_API_KEY"):
        monkeypatch.delenv(k, raising=False)


# --------------------------------------------------------------------------- #
# Greenhouse (Interpath)
# --------------------------------------------------------------------------- #
GREENHOUSE = {
    "jobs": [
        {"id": 1, "title": "Phlebotomist/Processor", "absolute_url": "https://job-boards.greenhouse.io/interpath/jobs/1",
         "location": {"name": "Bellevue, Washington"}, "updated_at": "2026-12-01T10:00:00-08:00",
         "first_published": "2026-11-28T09:00:00-08:00"},
        {"id": 2, "title": "Courier", "absolute_url": "https://job-boards.greenhouse.io/interpath/jobs/2",
         "location": {"name": "Bellevue, Washington"}},
        {"id": 3, "title": "Phlebotomist PRN", "absolute_url": "https://job-boards.greenhouse.io/interpath/jobs/3",
         "location": {"name": "Tacoma, WA; Everett, WA"}},
    ]
}


def test_greenhouse_filters_titles_and_picks_in_area_location(tmp_path):
    s, sess = _make(GreenhouseScraper, {"boards-api.greenhouse.io/v1/boards/interpath/jobs": GREENHOUSE}, tmp_path)
    ops = s.scrape()
    assert [o["position_title"] for o in ops] == ["Phlebotomist/Processor", "Phlebotomist PRN"]
    first, prn = ops
    assert first["employer_name"] == "Interpath Laboratory"
    assert (first["city"], first["state"]) == ("Bellevue", "WA")
    assert first["date_posted"] == date(2026, 11, 28)
    assert prn["city"] == "Everett"  # in-area site chosen over Tacoma
    assert prn["role_type"] == "per_diem"
    assert GreenhouseScraper.complete_listing is True


# --------------------------------------------------------------------------- #
# Workable (Northwest Ambulance)
# --------------------------------------------------------------------------- #
WORKABLE = {
    "name": "Northwest Ambulance",
    "jobs": [
        {"title": "Emergency Medical Technician EMT", "shortcode": "E42C64B6B1",
         "employment_type": "Full-time", "url": "https://apply.workable.com/j/E42C64B6B1",
         "published_on": "2026-06-23", "city": "Mountlake Terrace", "state": "Washington",
         "country": "United States", "locations": []},
        {"title": "Dispatcher", "shortcode": "18DD8676C8", "employment_type": "Full-time",
         "url": "https://apply.workable.com/j/18DD8676C8", "city": "Everett", "state": "Washington"},
    ],
}


def test_workable_merges_multi_site_job(tmp_path):
    board = {"jobs": [
        {"title": "Emergency Medical Technician EMT", "url": "https://apply.workable.com/j/C29", "city": "Fife", "state": "Washington"},
        {"title": "Emergency Medical Technician EMT", "url": "https://apply.workable.com/j/C29", "city": "Mountlake Terrace", "state": "Washington"},
    ]}
    s, _ = _make(WorkableScraper, {"widget/accounts/northwest-ambulance": board}, tmp_path)
    ops = s.scrape()
    assert len(ops) == 1 and ops[0]["city"] == "Mountlake Terrace"


def test_workable_keeps_emt_drops_dispatch(tmp_path):
    s, _ = _make(WorkableScraper, {"widget/accounts/northwest-ambulance": WORKABLE}, tmp_path)
    ops = s.scrape()
    assert len(ops) == 1
    op = ops[0]
    assert op["employer_name"] == "Northwest Ambulance"
    assert (op["city"], op["state"]) == ("Mountlake Terrace", "WA")
    assert op["role_type"] == "full_time"
    assert op["date_posted"] == date(2026, 6, 23)


# --------------------------------------------------------------------------- #
# USAJobs
# --------------------------------------------------------------------------- #
def _usajobs(params):
    return {"SearchResult": {"SearchResultItems": [{"MatchedObjectDescriptor": {
        "PositionID": "VHA-123", "PositionTitle": "Health Technician (Phlebotomy)",
        "PositionURI": "https://www.usajobs.gov/job/123",
        "OrganizationName": "Veterans Health Administration",
        "PositionLocation": [{"CityName": "Seattle, Washington", "CountrySubDivisionCode": "Washington"}],
        "PositionSchedule": [{"Name": "Full-time", "Code": "1"}],
        "PublicationStartDate": "2026-12-01T00:00:00.0000",
        "ApplicationCloseDate": "2026-12-20T23:59:59.9970",
    }}]}}


def test_usajobs_skips_without_keys(tmp_path):
    s, sess = _make(USAJobsScraper, {"data.usajobs.gov": _usajobs}, tmp_path)
    assert s.scrape() == []
    assert sess.calls == []


def test_usajobs_maps_fields_and_sends_auth_headers(tmp_path, monkeypatch):
    monkeypatch.setenv("USAJOBS_API_KEY", "k")
    monkeypatch.setenv("USAJOBS_USER_AGENT", "me@example.com")
    s, sess = _make(USAJobsScraper, {"data.usajobs.gov": _usajobs}, tmp_path)
    ops = s.scrape()
    assert len(ops) == 1  # same posting from every keyword/area, deduped by URL
    op = ops[0]
    assert op["position_title"] == "Health Technician (Phlebotomy)"
    assert (op["city"], op["state"]) == ("Seattle", "WA")
    assert op["application_deadline"] == date(2026, 12, 20)
    assert op["role_type"] == "full_time"
    h = sess.calls[0]["headers"]
    assert h["Authorization-Key"] == "k" and h["User-Agent"] == "me@example.com"
    assert USAJobsScraper.complete_listing is False


# --------------------------------------------------------------------------- #
# Adzuna
# --------------------------------------------------------------------------- #
def _adzuna(params):
    return {"results": [
        {"id": "a1", "title": "<strong>Phlebotomist</strong> - Lynnwood",
         "company": {"display_name": "Quest Diagnostics"},
         "location": {"display_name": "Lynnwood, Snohomish County", "area": ["US", "Washington", "Snohomish County", "Lynnwood"]},
         "redirect_url": "https://www.adzuna.com/land/ad/a1?utm_source=SECRET", "created": "2026-12-10T08:00:00Z",
         "contract_time": "part_time"},
        {"id": "a2", "title": "Sales Associate", "company": {"display_name": "X"},
         "location": {"area": ["US", "Washington", "King County", "Seattle"]},
         "redirect_url": "https://www.adzuna.com/land/ad/a2"},
    ]}


def test_adzuna_strips_tracking_params_holding_app_id():
    from radar.scrapers.adzuna import clean_url

    url = "https://www.adzuna.com/land/ad/6001?se=abc&utm_medium=api&utm_source=MYAPPID"
    assert clean_url(url) == "https://www.adzuna.com/land/ad/6001?se=abc"


def test_adzuna_area_depths():
    from radar.scrapers.adzuna import split_area

    assert split_area(["US", "Washington", "King County", "Seattle"]) == ("Seattle", "King", "WA")
    assert split_area(["US", "Washington", "Sheridan Park"]) == ("Sheridan Park", None, "WA")
    assert split_area(["US", "Washington", "Snohomish County"]) == (None, "Snohomish", "WA")


def test_adzuna_paces_under_per_minute_cap():
    assert AdzunaScraper(cache_dir="/tmp/x").rate_limit >= 60 / 25


def test_adzuna_query_budget():
    qs = _queries()
    # 2 what_or + 9 what_phrase with the shipped keyword config
    # (11 per area, 22/day: inside Adzuna's 25/min and 250/day).
    assert sum("what_or" in q for q in qs) == 2
    assert len(qs) == 11
    assert {"what_phrase": "medical assistant"} in qs


def test_adzuna_maps_fields(tmp_path, monkeypatch):
    monkeypatch.setenv("ADZUNA_APP_ID", "id")
    monkeypatch.setenv("ADZUNA_APP_KEY", "key")
    s, sess = _make(AdzunaScraper, {"api.adzuna.com": _adzuna}, tmp_path)
    ops = s.scrape()
    assert len(ops) == 1
    op = ops[0]
    assert op["position_title"] == "Phlebotomist - Lynnwood"  # highlight tags stripped
    assert "SECRET" not in op["source_url"] and "SECRET" not in op["raw_json"]
    assert (op["city"], op["county"], op["state"]) == ("Lynnwood", "Snohomish", "WA")
    assert op["role_type"] == "part_time"
    assert sess.calls[0]["params"]["distance"] == 40  # 25 miles in km


# --------------------------------------------------------------------------- #
# JSearch
# --------------------------------------------------------------------------- #
def _jsearch(params):
    return {"status": "OK", "data": {"cursor": None, "jobs": [
        {"job_id": "j1", "job_title": "EMT - Per Diem", "employer_name": "AMR",
         "job_publisher": "Indeed", "job_apply_link": "https://www.indeed.com/viewjob?jk=1",
         "apply_options": [{"publisher": "Indeed", "apply_link": "https://www.indeed.com/viewjob?jk=1", "is_direct": False},
                           {"publisher": "AMR Careers", "apply_link": "https://careers.amr.example/1", "is_direct": True}],
         "job_city": "Tukwila", "job_state": "WA", "job_employment_type": "Part-time",
         "job_posted_at_datetime_utc": "2026-12-09T00:00:00.000Z"},
        {"job_id": "j2", "job_title": "Phlebotomist", "employer_name": "Labcorp",
         "job_apply_link": "https://www.indeed.com/viewjob?jk=2", "apply_options": [],
         "job_city": "Everett", "job_state": "Washington"},
    ]}}


def test_jsearch_link_ranking_skips_mirrors():
    from radar.scrapers.jsearch import _best_url

    job = {"job_apply_link": "https://www.jobleads.com/us/job/x",
           "apply_options": [{"publisher": "JobLeads", "apply_link": "https://www.jobleads.com/us/job/x"},
                             {"publisher": "Glassdoor", "apply_link": "https://www.glassdoor.com/x"},
                             {"publisher": "LinkedIn", "apply_link": "https://www.linkedin.com/jobs/x"}]}
    assert _best_url(job) == "https://www.linkedin.com/jobs/x"
    only_mirror = {"job_apply_link": "https://www.jobleads.com/us/job/y", "apply_options": []}
    assert _best_url(only_mirror) == "https://www.jobleads.com/us/job/y"


def test_neighborhoods_map_to_cities():
    from radar.locations import normalize_city

    assert normalize_city("Juanita", "King") == "Kirkland"
    assert normalize_city("International", "King County") == "Seattle"
    assert normalize_city("Pinehurst", "Snohomish") == "Everett"
    assert normalize_city("Pinehurst", "King") == "Seattle"
    assert normalize_city("Lynnwood", "Snohomish") == "Lynnwood"
    assert normalize_city(None) is None


def test_jsearch_prefers_direct_link_and_budget(tmp_path, monkeypatch):
    monkeypatch.setenv("JSEARCH_API_KEY", "k")
    s, sess = _make(JSearchScraper, {"api.openwebninja.com/jsearch/search-v2": _jsearch}, tmp_path)
    ops = s.scrape()
    assert len(sess.calls) == 6  # 3 queries x 2 areas
    assert {c["headers"]["x-api-key"] for c in sess.calls} == {"k"}
    assert sess.calls[0]["params"]["query"] == "EMT jobs in Seattle, WA"
    by_title = {o["position_title"]: o for o in ops}
    emt = by_title["EMT - Per Diem"]
    assert emt["source_url"] == "https://careers.amr.example/1"
    assert emt["role_type"] == "per_diem"
    assert json.loads(emt["raw_json"])["publisher"] == "Indeed"
    assert by_title["Phlebotomist"]["state"] == "WA"
    assert by_title["Phlebotomist"]["source_url"].startswith("https://www.indeed.com/")


# --------------------------------------------------------------------------- #
# fetch_json caching never keys on secret headers
# --------------------------------------------------------------------------- #
def test_fetch_json_cache_hit_ignores_headers(tmp_path, monkeypatch):
    monkeypatch.setenv("JSEARCH_API_KEY", "secret-1")
    s, sess = _make(JSearchScraper, {"openwebninja": _jsearch}, tmp_path)
    s.scrape()
    first = len(sess.calls)
    monkeypatch.setenv("JSEARCH_API_KEY", "secret-2")
    s.scrape()
    assert len(sess.calls) == first  # served from cache
    for f in tmp_path.iterdir():
        assert "secret" not in f.name


# --------------------------------------------------------------------------- #
# Pipeline: partial-listing sources close only after going stale
# --------------------------------------------------------------------------- #
class _Src:
    def __init__(self, name, items, complete):
        self.name, self._items, self.complete_listing = name, items, complete

    def scrape(self):
        return list(self._items)


def _item(src, n):
    return {"source": src, "source_url": f"https://e/{src}/{n}", "employer_name": "Lab",
            "position_title": f"Phlebotomist {n}", "city": "Seattle", "county": None,
            "state": "WA", "role_type": "full_time", "status": "open"}


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    import radar.db as db

    monkeypatch.setenv("RADAR_DB_PATH", str(tmp_path / "radar.db"))
    db.reset_engine()
    db.init_db()
    yield db
    db.reset_engine()


def test_partial_source_not_closed_on_first_miss(temp_db):
    from radar import pipeline
    from radar.models import Opening

    run = lambda srcs: pipeline.run_scan(scrapers=srcs, normalize_fn=lambda x: list(x), send_alerts=False)
    run([_Src("board", [_item("board", 1)], True), _Src("search", [_item("search", 1)], False)])
    r2 = run([_Src("board", [], True), _Src("search", [], False)])
    closed = {o["source"] for o in r2.closed_openings}
    assert closed == {"board"}  # search result survives one miss

    # Age the search row past the stale window: now it closes.
    with temp_db.get_session() as session:
        row = session.query(Opening).filter_by(source="search").one()
        row.last_seen = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=15)
        session.commit()
    r3 = run([_Src("search", [], False)])
    assert {o["source"] for o in r3.closed_openings} == {"search"}


# --------------------------------------------------------------------------- #
# Workday
# --------------------------------------------------------------------------- #
def test_workday_helpers():
    assert parse_ats_id("labcorp.wd1/External") == ("labcorp", "wd1", "External")
    with pytest.raises(ValueError):
        parse_ats_id("labcorp/External")
    assert location_from_path("/job/Mountlake-Terrace-WA/Phlebotomist_R1") == ("Mountlake Terrace", "WA")
    today = date(2026, 12, 12)
    assert posted_on_to_date("Posted Today", today) == today
    assert posted_on_to_date("Posted Yesterday", today) == date(2026, 12, 11)
    assert posted_on_to_date("Posted 3 Days Ago", today) == date(2026, 12, 9)
    assert posted_on_to_date("Posted 30+ Days Ago", today) is None


def _workday(params):
    return {"total": 2, "jobPostings": [
        {"title": "Phlebotomist", "externalPath": "/job/Bellevue-WA/Phlebotomist_R100",
         "locationsText": "Bellevue, WA", "postedOn": "Posted Today", "bulletFields": ["R100"]},
        {"title": "Registered Nurse", "externalPath": "/job/Bellevue-WA/RN_R101",
         "locationsText": "Bellevue, WA", "postedOn": "Posted Today"},
    ]}


def test_workday_posts_search_and_builds_urls(tmp_path, monkeypatch):
    monkeypatch.setenv("RADAR_ENABLE_ALL_SOURCES", "1")
    s, sess = _make(WorkdayScraper, {"/wday/cxs/": _workday}, tmp_path)
    ops = s.scrape()
    urls = {o["source_url"] for o in ops}
    assert "https://overlakemedicalcenter.wd5.myworkdayjobs.com/Overlake_External_Career_Site/job/Bellevue-WA/Phlebotomist_R100" in urls
    assert all(o["position_title"] == "Phlebotomist" for o in ops)  # RN dropped
    assert all(c["method"] == "POST" for c in sess.calls)
    assert WorkdayScraper.complete_listing is False


# --------------------------------------------------------------------------- #
# NEOGOV (GovernmentJobs site-wide search)
# --------------------------------------------------------------------------- #
GJ_HTML = """<ul>
<li class="job-item"><a class="job-details-link" href="/jobs/111-c/emt-trainee">EMT Trainee</a>
  <div class="job-organization">King County</div><span class="job-location">Seattle, WA</span></li>
<li class="job-item"><a class="job-details-link" href="/jobs/222-c/accountant">Accountant</a>
  <div class="job-organization">King County</div><span class="job-location">Seattle, WA</span></li>
<li class="job-item"><a class="job-details-link" href="/jobs/333-c/phlebotomist">Phlebotomist</a>
  <div class="job-organization">Snohomish Health District</div><span class="job-location">Everett, WA</span></li>
</ul>"""


def test_neogov_unwraps_json_and_parses_items():
    from radar.scrapers.neogov import parse_results, unwrap

    wrapped = json.dumps({"success": True, "view1": GJ_HTML, "view2": "<div>" + "x" * 5000 + "</div>", "jobCount": 3})
    assert unwrap(wrapped) == GJ_HTML
    rows = parse_results(wrapped)
    assert [r["title"] for r in rows] == ["EMT Trainee", "Accountant", "Phlebotomist"]
    assert rows[2]["org"] == "Snohomish Health District"
    assert rows[0]["url"] == "https://www.governmentjobs.com/jobs/111-c/emt-trainee"


def test_neogov_scrape_filters_and_dedupes(tmp_path):
    s, sess = _make(NeogovScraper, {"governmentjobs.com/jobs": GJ_HTML}, tmp_path)
    ops = s.scrape()
    assert sorted(o["position_title"] for o in ops) == ["EMT Trainee", "Phlebotomist"]
    emt = [o for o in ops if o["position_title"] == "EMT Trainee"][0]
    assert (emt["employer_name"], emt["city"]) == ("King County", "Seattle")
    assert sess.calls[0]["params"]["keyword"] == "EMT"
    assert sess.calls[0]["headers"]["X-Requested-With"] == "XMLHttpRequest"


# --------------------------------------------------------------------------- #
# Dayforce (Bloodworks)
# --------------------------------------------------------------------------- #
def _portal(postings_embedded):
    queries = [{"queryKey": ["site-info"], "state": {"data": {"result": {
        "clientNamespace": "bloodworks", "careerSiteXRefCode": "CANDIDATEPORTAL",
        "cultureCode": "en-US", "jobBoardId": 7}}}}]
    if postings_embedded:
        queries.append({"queryKey": ["job-postings"], "state": {"data": {"jobPostings": postings_embedded}}})
    nd = {"props": {"pageProps": {"dehydratedState": {"queries": queries}}}}
    return f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(nd)}</script></html>'


DF_POSTINGS = [
    {"jobPostingId": 501, "jobTitle": "Blood Collection Specialist, Associate",
     "postingLocations": [{"city": "Lynnwood", "state": "WA"}], "postingStartTimestampUTC": "2026-12-05T00:00:00Z"},
    {"jobPostingId": 502, "jobTitle": "Courier", "postingLocations": [{"city": "Seattle", "state": "WA"}]},
]


class _DFSession(FakeSession):
    def __init__(self, html, api):
        super().__init__({"/api/geo/bloodworks/jobposting/search": api})
        self.html = html

    def get(self, url, timeout=None):
        if "robots.txt" in url:
            return _Resp("", 404)
        return _Resp(self.html)


def test_dayforce_uses_embedded_postings(tmp_path, monkeypatch):
    from radar.scrapers.dayforce import DayforceScraper

    monkeypatch.setenv("RADAR_ENABLE_ALL_SOURCES", "1")

    sess = _DFSession(_portal(DF_POSTINGS), {})
    s = DayforceScraper(session=sess, rate_limit=0, cache_dir=tmp_path)
    ops = s.scrape()
    assert [o["position_title"] for o in ops] == ["Blood Collection Specialist, Associate"]
    op = ops[0]
    assert (op["city"], op["state"]) == ("Lynnwood", "WA")
    assert op["source_url"] == "https://jobs.dayforcehcm.com/en-US/bloodworks/CANDIDATEPORTAL/jobs/501"
    assert sess.calls == []  # no search POST needed


def test_dayforce_falls_back_to_search_api(tmp_path, monkeypatch):
    from radar.scrapers.dayforce import DayforceScraper

    monkeypatch.setenv("RADAR_ENABLE_ALL_SOURCES", "1")

    calls = []

    def api(params):
        calls.append(1)
        return {"jobPostings": DF_POSTINGS if len(calls) == 1 else [], "maxCount": 2}

    sess = _DFSession(_portal(None), api)
    s = DayforceScraper(session=sess, rate_limit=0, cache_dir=tmp_path)
    ops = s.scrape()
    assert len(ops) == 1
    assert sess.calls[0]["method"] == "POST"
    assert len(calls) == 1  # stopped at maxCount


def test_workday_disabled_by_config(tmp_path, monkeypatch):
    monkeypatch.delenv("RADAR_ENABLE_ALL_SOURCES", raising=False)
    s, sess = _make(WorkdayScraper, {"/wday/cxs/": _workday}, tmp_path)
    assert s.scrape() == [] and sess.calls == []
