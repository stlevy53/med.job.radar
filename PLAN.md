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

### Phase 3: Role classifier ✅ done
`radar/roles.py` classifies every title into:
- **Track:** EMT, Phlebotomy, or both.
- **Credential:** `EMT`, `EMT or EMR`, `MA-P`, `Will train` (trainee, phlebotomy school, Bloodworks' paid training), or `None listed` (lab assistant / specimen processing).
- **Excluded, with a reason:** volunteer, teaching (educator, instructor, adjunct, simulation), firefighter (covered by fd.job.radar), security, nursing licence, management, lab-science degree, dispatch, paramedic-only, and titles that say "non-phlebotomist".

It runs when a source builds an opening **and** when the dashboard renders, so a rule change re-checks every stored posting on the next build with no migration. Excluded rows are hidden; `/api/openings` now carries `track`, `track_label`, `credential`.

Tested against 70 hand-labeled real titles from the first live scans (`tests/fixtures/labeled_titles.yaml`), all passing. Cross-checked on the 80 published postings of 2026-12-12: hides exactly the 7 flagged by hand (volunteer EMT, security agent, EMT educator, simulation instructor, firefighter/EMT, 2x non-phlebotomist lab assistant).

Also in this phase:
- **DB persists between CI runs** (actions/cache), so first-seen dates, NEW badges and closed postings work. Push-triggered runs skip Adzuna and JSearch when a saved DB exists, keeping the free tiers for the daily scan.
- **Neighborhoods map to cities** (Juanita → Kirkland, International → Seattle, Pinehurst → Everett or Seattle by county) before dedupe, so one job listed under both merges into one row.
- **JSearch links:** employer's own link, then Indeed / LinkedIn / ZipRecruiter / Glassdoor, mirror sites (jobleads, learn4good) last.
- Scan log lists every title the filter dropped and why (`run_scan --report-filtered`); add misses to the labeled set.

Not done, on purpose: Medical Assistant roles (WA's MA-EMT credential may open some to EMTs) are not searched or shown yet. Decide in Phase 4.

### Phase 4: Dashboard ✅ done
- **Columns:** Employer, Location, Position (with employment-type tag), Track, Credential, Pay, Apply, Posted, Closing. The fire-era EMT Requirement column and `radar/requirements.py` are gone.
- **Filters:** Track, Credential, Employment type, County, Source, plus New / Closing soon / **Pay listed** toggles.
- **Pay:** shown only when the employer states it (JSearch, USAJobs, and Adzuna rows where `salary_is_predicted` is 0). Adzuna estimates are never shown. Sorts by hourly equivalent (yearly ÷ 2,080).
- **Closed postings hidden** from the page and API (the DB now persists, so they would pile up).
- **"Search on Indeed" buttons:** EMT and Phlebotomy, near Seattle and near Everett, 25-mile radius, last 14 days, newest first, with a note that Indeed can include Pierce/Kitsap jobs. Queries checked in a browser on 2026-12-12: `OR` and quoted phrases work; parentheses and `-exclusions` make Indeed return zero results, so they are not used.
- **Phones:** below 720px each posting is a stacked card with a visible Apply button.
- Classifier fix found while checking Indeed: Amazon's "Onsite Medical Representative" (an EMT role) and "ER … Tech" titles now count as EMT.

**Decision (2026-12-12, revised): hospital MA roles are in, on the EMT track.** WA's MA-EMT credential (SSB 5940; WAC 246-827-0530/0540/0550, effective 2025-08-01) needs only proof of an EMT credential, a diploma and a fee, with no exam or extra training, but is valid **only in a licensed hospital** (or an ED under a hospital's licence). A live probe found 29 in-area MA postings, almost all clinic jobs (Optum, Kaiser, private practices, staffing agencies, Seattle Children's OBCC clinic). So the rule is strict:
- `MA-EMT`: title names a hospital setting (ED, inpatient, unit, hospital) or asks for MA-EMT.
- `MA-EMT (check setting)`: employer matches `hospital_systems` in employers.yaml and nothing says clinic.
- Excluded with a reason: clinic titles/employers, non-hospital employers, and Certified MA (CMA/MA-C) roles.

On the 29 live postings this shows 3 (Virginia Mason Franciscan, Seattle Children's Rehab Medicine, CommonSpirit), all "check setting". Searches add "medical assistant" (Adzuna, USAJobs, NEOGOV) and "hospital medical assistant jobs" (JSearch; 6 calls/day, ~180/month of 200).

### Phase 5: Deploy + alerts ✅ built; email waits on SMTP secrets
- Site deployed on GitHub Pages; the daily scan runs at 17:00 UTC; the DB persists between runs.
- API keys are repository secrets; push runs skip Adzuna and JSearch to save their free tiers.
- **Daily email of new postings** (`radar/alerts.py`):
  - Grouped by track (EMT / Phlebotomy), each with credential, stated pay, employment type, deadline, apply link, and a link to the dashboard. Plain text plus an HTML version with clickable titles.
  - Runs through the same role filter, neighborhood mapping and closed-posting rule as the dashboard, so it never lists a job the site hides.
  - New postings only by default; status/deadline changes are off.
  - Sent only from the scheduled run or a manual run, and only when a saved DB was restored (a fresh DB would make every posting "new").
  - Ignores the example.com placeholders in `settings.example.yaml`, so missing secrets mean no email rather than mail to a placeholder.
  - `scripts/send_test_email.py` sends a sample; pushing to a `probe/email*` branch runs it in CI.
- **Needs:** `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `ALERT_TO` (and optionally `ALERT_FROM`) as repository secrets. For Gmail: `smtp.gmail.com`, port 587, the full Gmail address, and a 16-character app password (requires 2-Step Verification).

### Phase 6: Apply Kit 💤 proposed, not started
A shared, AI-powered page where the candidate pastes a posting and gets a fit check, tailored resume, cover note, screening answers and a tracker, running on her own Claude account with her resume in private storage. Full plan, open checks and questions: **[docs/APPLY_KIT_PLAN.md](docs/APPLY_KIT_PLAN.md)**. Waiting on the candidate's go-ahead.

## Not doing
- **Scraping indeed.com, LinkedIn or ZipRecruiter directly.** Their terms forbid automated access, Indeed's robots.txt blocks job pages, and plain requests get Indeed's security-check page. Indeed coverage comes from JSearch (phase 2) and the "Search on Indeed" buttons (phase 4) instead.
- **Paramedic-only roles.** Out of scope for her credentials (King County Medic One is the exception: it hires EMTs into paid paramedic training, so it stays in).

## Open questions
- ATS still unknown for Providence Swedish, MultiCare, EvergreenHealth, Seattle Children's, Virginia Mason Franciscan (their careers pages block automated requests or link nothing identifiable). Covered by Adzuna/JSearch meanwhile.
- Workday and Dayforce might work from a different host (e.g. a scheduled run on a home machine). Not pursued.
- Indeed's current URL format for the job-type filter (older `jt=` parameter vs. newer `sc=` encoding). Test in a browser when building the buttons.
- Plasma centers (CSL, BioLife, Grifols, Octapharma) hire phlebotomists: list them directly or rely on Adzuna?
