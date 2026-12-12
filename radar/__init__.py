"""Med Job Radar — EMT + phlebotomy job openings in King & Snohomish counties, WA.

Pulls postings from employer hiring systems (Workday, Greenhouse, Workable,
Dayforce, NEOGOV) and job APIs (USAJobs, Adzuna), keeps only King and
Snohomish county roles, normalizes/dedupes into SQLite, and surfaces them on
a web dashboard with optional email/Slack alerts.
"""

__version__ = "0.1.0"
