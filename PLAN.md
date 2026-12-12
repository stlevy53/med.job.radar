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

### Phase 2: Source adapters
One module per hiring system in `radar/scrapers/`, each registered and fed by `employers.yaml`. Order is cheapest and most reliable first:

1. **Greenhouse** (public JSON board API). First target: Interpath Laboratory.
2. **Workable** (public JSON). First target: Northwest Ambulance (confirm account slug).
3. **USAJobs** (official API, free key). VA Puget Sound and any other federal roles in the two counties.
4. **Adzuna** (official API, free key, about 1,000 calls/month). The wide net: catches employers we have not listed. One query per keyword per county per day fits easily.
5. **Workday** (careers-site JSON endpoint). UW Medicine first, then any other health system found to be on Workday.
6. **NEOGOV** (reuse fd.job.radar's JSON-LD approach with medical keywords). King County, Snohomish County, public hospital districts.
7. **Dayforce**. Bloodworks Northwest. Least predictable; may need extra parsing work.

Before each adapter: confirm the employer's ATS and ID by fetching one real posting, then set `verified: true`. Each adapter gets saved-response fixtures and tests, like fd.job.radar.

**Done when:** a CI scan returns real postings from at least four sources, and the scope gate's drop list shows no in-area cities.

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

### Phase 5: Deploy + alerts
- Create the repo's Pages site (same workflow as fd.job.radar).
- Add `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `USAJOBS_API_KEY`, `USAJOBS_USER_AGENT` as repository secrets.
- Optional: daily email of NEW postings to the candidate (SMTP secrets + drop `--no-alerts` in CI).
- Consider twice-daily scans: hospital and lab postings fill faster than fire department ones.

## Not doing
- **Indeed / LinkedIn / ZipRecruiter scraping.** Their terms forbid it. Adzuna's API covers much of the same ground legitimately.
- **Paramedic-only roles.** Out of scope for her credentials (King County Medic One is the exception: it hires EMTs into paid paramedic training, so it stays in).

## Open questions
- Which ATS each hospital uses (Providence Swedish, MultiCare, EvergreenHealth, Overlake, Kaiser, Seattle Children's, Virginia Mason Franciscan). Check during phase 2.
- Whether Dayforce exposes a usable feed for Bloodworks.
- Whether Workday's JSON endpoint behaves the same for every health system on it.
- Plasma centers (CSL, BioLife, Grifols, Octapharma) hire phlebotomists: list them directly or rely on Adzuna?
