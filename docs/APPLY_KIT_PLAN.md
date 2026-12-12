# Apply Kit: plan (not built yet)

**Status:** proposed, waiting on the candidate's go-ahead. Nothing here is built.
**Goal:** turn "I found a job on Med Job Radar" into a ready-to-send application in a few minutes, without automating the submit step.

## What it is

A shared web page (an AI-powered Claude artifact) the candidate opens from a link and signs into with **her own free Claude account**. For each job she pastes in, it produces:

1. **Fit check:** credential match (EMT, MA-P, MA-EMT), license, shift, driving-record and physical requirements, and any gaps.
2. **Tailored one-page resume:** her master resume reordered and reworded for that role (ED tech vs. phlebotomist vs. ambulance EMT lead with different things).
3. **Short cover note.**
4. **Answers to common screening questions** (availability, certifications and dates, why this role).
5. **Tracker:** job, date applied, status, follow-up date.

She clicks Submit on each employer's site herself.

## How it works

| Piece | Choice | Why |
| --- | --- | --- |
| Hosting | Claude artifact shared by link | No server, no API keys to manage |
| AI | The page asks Claude (`sample` capability) | Runs on the **viewer's** account: usage counts against her plan, not the owner's |
| Resume | She pastes it once; stored in **her private storage** (`db`, `data/users/<id>/`) | Never baked into the page, so no one else with the link sees her contact details; private even from the page owner |
| Tracker | Same private storage | Per-person, survives between visits |
| Job input | She pastes the posting text (and link) | The page cannot fetch other websites itself |
| Dashboard tie-in | "Apply kit" link on each Med Job Radar row | To test: whether the page can receive the job's title/employer/link from the URL. Fallback: a "copy job details" button she pastes into the kit |

## Guardrails

- Uses only facts from her master resume. Never adds experience, certifications or dates she does not have (that is how applicants get disqualified).
- Credentials come from what she has entered, not from guesses.
- No auto-submit, no stored passwords. Applications include attestations she should read.
- Every output is editable before she uses it.

## Before building: check these

1. **She has a Claude account** (free works). Usage on AI-powered artifacts counts against the viewer's own limits.
2. **The owner's plan can share outside its organization.** On Team/Enterprise plans, artifacts may be limited to the organization; on personal plans the Share dialog offers a link anyone can open.
3. **Free-plan limits** are enough for a few kits a day (not yet checked).
4. **Resume is current:** add the WA Medical Assistant-Phlebotomist (MA-P) credential and a phlebotomy skills line (venipuncture, capillary draws, order of draw, specimen handling); count ride-along hours; fix the years-of-experience line to match the dates. If she pursues hospital MA roles, add MA-EMT once issued.

## Questions for the candidate

- Phone or laptop as her main device for applying?
- Does she want cover notes at all, or only for some roles?
- Is the tracker useful, or does she already keep one?
- Which roles first: EMT/ED tech, phlebotomy, or both?

## Build steps (when approved)

1. Page with resume vault, paste-a-posting form, and the four outputs. Test with three real postings from the dashboard (one EMT, one phlebotomy, one MA-EMT).
2. Tracker view.
3. Dashboard "Apply kit" links (test URL pass-through; fall back to copy button).
4. Share link with her; she does one real application end to end; adjust.

Later, if it earns its keep: have the daily scan pre-build kits for the best new matches.

## Alternative considered

**A skill in her own Claude account** (Customize > Skills; available on the Free plan with code execution on). She would type "apply kit for [link]" in a normal chat, and Claude could read the posting from the link itself. More setup for her, no tracker, no dashboard link. Kept as a fallback if sharing the page outside the owner's plan is not possible.

## References

- Usage on shared AI-powered artifacts counts against each viewer's plan: https://support.claude.com/en/articles/17153992
- Sharing and who can open artifacts: https://support.claude.com/en/articles/9547008-publishing-remixing-and-sharing-artifacts
- Skills on Free/Pro/Max plans: https://support.claude.com/en/articles/12512180
- WA MA-EMT credential rules (WSR 25-13-095): https://lawfilesext.leg.wa.gov/law/wsr/2025/13/25-13-095.htm
