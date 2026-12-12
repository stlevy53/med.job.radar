# Med Job Radar

A scheduled Python tool that answers: **"Which EMT and phlebotomy jobs are
open in King and Snohomish counties, WA, right now, and which are new?"**

It pulls postings from employers' hiring systems (Workday, Greenhouse,
Workable, Dayforce, NEOGOV) and official job APIs (USAJobs, Adzuna, JSearch for Indeed and other boards), drops
anything outside King and Snohomish counties, normalizes and dedupes into
SQLite, and publishes a filterable dashboard to GitHub Pages. Optional
email/Slack alerts fire on new postings.

Sibling project of [fd.job.radar](https://github.com/stlevy53/fd.job.radar),
built on the same pipeline. See **[PLAN.md](PLAN.md)** for phases and status.

## How the pieces fit

```
employers.yaml → ATS adapters ─┐
Adzuna / USAJobs / JSearch ────┴→ King/Snohomish gate → normalize + dedupe
                                   → SQLite → dashboard (GitHub Pages)
                                            ↘ diff vs prior scan → alerts
```

| Module | Responsibility | Status |
| --- | --- | --- |
| `radar/models.py` | `Opening` ORM model, `NormalizedOpening` shape, `compute_uid` | ✅ |
| `radar/db.py` | Engine/session, `init_db()`, idempotent `upsert_opening()` | ✅ |
| `radar/locations.py` | City → county lookup and the `in_scope()` King/Snohomish gate | ✅ |
| `radar/employers.py` | Loads and validates `config/employers.yaml` | ✅ |
| `radar/normalize.py` | Employer-name canonicalization + cross-source dedupe | ✅ |
| `radar/pipeline.py` | scrape → scope gate → normalize → upsert → diff → alert | ✅ |
| `radar/scrapers/base.py` | Robots, rate limit, cache, retries, registry | ✅ |
| `radar/scrapers/*.py` | Workable, Greenhouse, NEOGOV, USAJobs, Adzuna, JSearch (+ Workday, Dayforce disabled) | ✅ Phase 2 |
| `radar/roles.py` | Role classifier: track, credential, exclusion reason | ✅ Phase 3 |
| `radar/requirements.py` | EMT requirement label (to be replaced by Track/Credential) | ⏳ Phase 3 |
| `radar/web/` | Flask dashboard; `scripts/build_static.py` bakes it for Pages | ✅ |

## Setup

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env             # optional: API keys, alert settings
pytest
```

## Usage

```bash
python scripts/run_scan.py                 # scrape, gate, dedupe, store, alert
python scripts/run_scan.py --no-alerts --sources greenhouse,adzuna
python scripts/serve.py                    # dashboard at http://127.0.0.1:5000
python scripts/build_static.py             # bake site/ for GitHub Pages
```

`python scripts/probe_sources.py --deep` runs every source against the live
endpoints and prints counts and samples without touching the database. In CI
it runs on any push to a `probe/*` branch (`.github/workflows/probe.yml`).

`run_scan.py` flags: `--force-refresh` (bypass HTTP cache), `--sources a,b`,
`--mark-closed/--no-mark-closed` (default on), `--no-alerts`, `--quiet`.

The scan summary lists postings the scope gate dropped, grouped by place. If
an in-area city shows up there, add it to `WA_CITY_COUNTY` in
`radar/locations.py`.

## Adding an employer

Add an entry to `config/employers.yaml`. Leave `ats` / `ats_id` null until
you've confirmed them against a real posting; a wrong ID is worse than none.
`pytest` validates the file (known ATS types, canonical names, no duplicates).

## Hosting on GitHub Pages

Same setup as fd.job.radar: `.github/workflows/pages.yml` runs a scan on a
GitHub runner daily at 17:00 UTC (and on every push to `main`), bakes the
dashboard to static files, and deploys to
`https://stlevy53.github.io/med.job.radar/`.

API keys for the Adzuna, USAJobs and JSearch sources go in **repository
secrets** (`ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `USAJOBS_API_KEY`,
`USAJOBS_USER_AGENT`, `JSEARCH_API_KEY`).

### Daily email

The scheduled run emails new postings (grouped by EMT / Phlebotomy, with
credential, pay and apply links) when these secrets are set: `SMTP_HOST`,
`SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `ALERT_TO` (comma-separated),
optionally `ALERT_FROM`. Gmail: `smtp.gmail.com`, port `587`, your Gmail
address, and an app password (needs 2-Step Verification). Code pushes never
send email. Check the setup by pushing to a `probe/email-test` branch, which
sends one sample email.
Sources with missing keys skip cleanly. 

## Data model

- **Identity:** `uid` (SHA-256 of source + employer + title + url)
- **Location:** `employer_name`, `city`, `county`, `state`
- **Role:** `position_title`, `role_type` (`full_time`/`part_time`/`per_diem`/`temporary`/`other`), `vacancies`
- **Status:** `status` (`open`/`continuous`/`upcoming`/`closed`), `source`, `source_url`
- **Dates:** `date_posted`, `application_deadline`
- **Tracking:** `first_seen`, `last_seen`, `last_changed`, `raw_json`
