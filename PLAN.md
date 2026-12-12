# Med Job Radar: build plan

**Goal:** one page that answers "which EMT and phlebotomy jobs are open in King
and Snohomish counties right now, and which are new?" Built for a candidate who
holds both an EMT and a phlebotomy certification.

**Approach:** reuse the fd.job.radar pipeline (scrape, normalize, dedupe,
SQLite, diff, alerts, static GitHub Pages site). Change only what the new job
market requires. The two projects share no code at runtime; this repo started
as a copy of fd.job.radar's plumbing.

## Why this differs from fd.job.radar

| | fd.job.radar | med.job.radar |
| --- | --- | --- |
| Who posts | ~20 fire departments via 3 testing aggregators | Dozens of private employers, each on its own hiring system |
| Source model | One scraper per aggregator site | One adapter per hiring system (ATS), employers listed in `config/employers.yaml` |
| Geography | All of WA | King + Snohomish only, enforced by a scope gate in the pipeline |
| Deadlines | Usually posted | Usually not. "Posted" date, NEW badge and "disappeared" matter more |
| Job titles | "Firefighter/EMT" | Messy: "Blood Collection Specialist", "Patient Service Tech", "ED Technician" |

## Phases

### Phase 1: Scaffold ✅ done
- Copied the pipeline, DB layer, scraper base, dashboard, static build and Pages workflow.
- Removed the fire-only scrapers (PST, NTN, NEOGOV firefighter, department site) and their fixtures.
- Renamed department to employer everywhere (`employer_name`, Employer column).
- `role_type` now means employment type: full_time, part_time, per_diem, temporary, other.
- Dropped the fire-only `testing_deadline` field.
- Employer-name canonicalization with an alias table (AMR / Global Medical Response, Bloodworks NW, legal suffixes).
- Dedupe key now includes city, since big employers post one title at many sites.
- Scope gate: only King/Snohomish postings are kept; drops are counted and the top unknown places print in the scan summary.
- `config/employers.yaml` seed + validated loader (`radar/employers.py`).
- Removed fd.job.radar's Google Analytics tag (it would have reported to the fire site's property).
- 77 tests passing.

### Phase 2: Source adapters 🟡 built; waiting on API keys
Every source lives in `radar/scrapers/`, is registered, and is driven by `config/employers.yaml`. Each was run against the real endpoint on a GitHub runner (`probe.yml`, triggered by pushing to a `probe/*` branch).

| Source | Status | Notes |
| --- | --- | --- |
| Workable | ✅ live | Northwest Ambulance. Full board, multi-site jobs merged by URL. |
| Greenhouse | ✅ live | Interpath. 17 phlebotomy postings on 2026-12-12, none in King/Snohomish that day. |
| NEOGOV | ✅ live | GovernmentJobs site-wide search (all public agencies) by keyword + city radius. Reads the `view1` HTML in the JSON the page itself loads. |
| USAJobs | ⏳ needs key | Built and tested; skips cleanly until `USAJOBS_API_KEY` + `USAJOBS_USER_AGENT` are set. |
| Adzuna | ⏳ needs key | ~20 calls/day. Skips until `ADZUNA_APP_ID` + `ADZUNA_APP_KEY` are set. |
| JSearch | ⏳ needs key | Indeed coverage via Google for Jobs, 4 calls/day. Skips until `JSEARCH_API_KEY` is set. |
| Workday | ⛔ disabled | UW Medicine (`uw.wd5/UWHires`), Overlake, Labcorp found. Workday answers HTTP 429 to the first request from GitHub runners. |
| Dayforce | ⛔ disabled | Bloodworks. Portal page loads; its search API answers 403 to non-browser clients. Not worked around by faking a browser. |

Disabled sources are listed with reasons under `disabled_sources` in employers.yaml; delete a line to turn one back on. Their employers' postings still arrive through Adzuna/JSearch once keys exist.

Also built in this phase:
- `fetch_json` / `fetch_text` on the base scraper (headers, POST, cache never keyed on secret headers, honors short `Retry-After`).
- **Partial-listing rule:** search APIs return only top matches, so their postings close after 14 days unseen instead of on the first miss. Full employer boards still close on the first miss.
- Dedupe treats an unstated employment type as compatible with any.
- First-pass title gate (`radar/roles.py`) for the two tracks; Phase 3 replaces it.
- ATS findings recorded: Kaiser (Taleo), AMR (iCIMS), Quest (Oracle Cloud) have no public feed and rely on Adzuna/JSearch.

**Done when:** a CI scan returns real in-area postings from at least four sources. Blocked on the three API keys.

### Phase 3: Role classifier
Replace `radar/requirements.py` (EMT-only, fire-oriented) with a classifier that tags every posting with:
- **Track:** EMT, Phlebotomy, or Either.
- **Credential needed:** EMT, MA-Phlebotomist, MA-EMT, or "will train".
- **Exclude:** paramedic-only, RN, medical lab scientist/technologist, and non-clinical roles that match a keyword by accident.

WA specifics to encode: phlebotomy requires a DOH medical assistant credential (MA-R cannot draw blood), and the MA-EMT credential lets EMTs work in clinic roles that most boards never tag as EMT jobs.

Build it against saved real postings so the rules are tested on actual titles.

**Done when:** the classifier is right on a hand-labeled set of 50+ real postings, with zero excluded roles leaking through.

### Phase 4: Dashboard
- Columns: Employer, Location, Position, Track, Credential, Employment type, Pay (when listed), Posted, Closing.
- Filters: Track, Credential, County, Employment type, NEW.
- Replace the EMT Requirement column.
- **"Search on Indeed" buttons:** pre-filtered links that open a live Indeed search, so she sees everything Indeed has (including what JSearch misses) and can set Indeed's own email alerts. One set per track (EMT, phlebotomy) per search center (Seattle, Everett), with title keywords, radius, job type and posted-within filters baked in. Indeed's location filter is a city + radius, not a county, so these links will show some Pierce/Kitsap jobs; label them so that's clear. Links are built from a small config block, not hard-coded, and each is opened in a browser to confirm the filters apply before shipping.

### Phase 5: Deploy + alerts
- Create the repo's Pages site (same workflow as fd.job.radar).
- Add `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `USAJOBS_API_KEY`, `USAJOBS_USER_AGENT`, `JSEARCH_API_KEY` as repository secrets.
- Optional: daily email of NEW postings to the candidate (SMTP secrets + drop `--no-alerts` in CI).
- Consider twice-daily scans: hospital and lab postings fill faster than fire department ones.

## Not doing
- **Scraping indeed.com, LinkedIn or ZipRecruiter directly.** Their terms forbid automated access, Indeed's robots.txt blocks job pages, and plain requests get Indeed's security-check page. Indeed coverage comes from JSearch (phase 2) and the "Search on Indeed" buttons (phase 4) instead.
- **Paramedic-only roles.** Out of scope for her credentials (King County Medic One is the exception: it hires EMTs into paid paramedic training, so it stays in).

## Open questions
- ATS still unknown for Providence Swedish, MultiCare, EvergreenHealth, Seattle Children's, Virginia Mason Franciscan (their careers pages block automated requests or link nothing identifiable). Covered by Adzuna/JSearch meanwhile.
- Workday and Dayforce might work from a different host (e.g. a scheduled run on a home machine). Not pursued.
- Indeed's current URL format for the job-type filter (older `jt=` parameter vs. newer `sc=` encoding). Test in a browser when building the buttons.
- Plasma centers (CSL, BioLife, Grifols, Octapharma) hire phlebotomists: list them directly or rely on Adzuna?
