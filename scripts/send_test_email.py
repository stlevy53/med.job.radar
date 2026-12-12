#!/usr/bin/env python
"""Send one sample alert email with the configured SMTP settings.

    python scripts/send_test_email.py

Uses two made-up postings so the format can be checked without waiting for
real new jobs. Prints whether it sent; never prints credentials.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from radar import alerts  # noqa: E402
from radar.pipeline import ScanResult  # noqa: E402


def main() -> int:
    cfg = alerts.load_alert_config()
    if not cfg.email.active:
        missing = [n for n, v in (("SMTP_HOST", cfg.email.host), ("ALERT_TO", cfg.email.to_addrs),
                                  ("SMTP_USERNAME", cfg.email.username)) if not v]
        print(f"Email not configured (missing: {', '.join(missing)}); nothing sent.")
        return 1
    scan = ScanResult()
    scan.new_openings = [
        {"position_title": "EMT Part Time", "employer_name": "Sample Ambulance Co (TEST)",
         "city": "Seattle", "county": "King", "status": "open", "role_type": "part_time",
         "source": "jsearch", "raw_json": json.dumps({"salary": [26, 32, "HOUR"]}),
         "source_url": "https://stlevy53.github.io/med.job.radar/"},
        {"position_title": "Phlebotomist", "employer_name": "Sample Lab (TEST)",
         "city": "Everett", "county": "Snohomish", "status": "open", "role_type": "full_time",
         "source": "adzuna", "raw_json": "{}",
         "source_url": "https://stlevy53.github.io/med.job.radar/"},
    ]
    subject, body = alerts.compose_message(scan, cfg.triggers)
    ok = alerts.send_email(cfg.email, "[TEST] " + subject, body, alerts.compose_html(scan, cfg.triggers))
    print(f"Test email sent to {len(cfg.email.to_addrs)} recipient(s): {ok}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
