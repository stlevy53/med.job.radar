"""Build a static, server-free version of the Med Job Radar dashboard.

GitHub Pages (and any static host) cannot run the Flask app or query SQLite
live, so this script bakes the *current DB contents* into files a static host
can serve:

* ``site/index.html`` — rendered through the **real Flask template** via the
  test client, so it is byte-for-byte the live dashboard (same 6-column table,
  NEW / closing-soon badges, filter <select> options, and the "Generated …"
  timestamp footer). Because ``app.js`` filters/sorts the pre-rendered rows in
  the DOM, all client-side behaviour keeps working with no server.
* ``site/openings.json`` — identical serialization to the ``/api/openings``
  endpoint (reused directly, no duplicated business logic).
* ``site/style.css`` / ``site/app.js`` — copied verbatim from
  ``radar/web/static/``.

The only transformation is rewriting Flask's absolute URLs (``/static/…`` and
``/api/openings``) to page-relative paths so the site works from a project
subpath such as ``https://<user>.github.io/<repo>/``. The live Flask app is
never modified.

Run it (from the repo root, venv active)::

    python scripts/build_static.py
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

# Make the repo root importable when run as a script.
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import radar.db as db  # noqa: E402
from radar.web.app import create_app  # noqa: E402

SITE_DIR = REPO_ROOT / "site"
STATIC_SRC = REPO_ROOT / "radar" / "web" / "static"
STATIC_ASSETS = ("style.css", "app.js", "favicon.svg")


def _relativize(html: str) -> str:
    """Rewrite Flask's absolute URLs to page-relative paths for static hosting.

    * ``/static/<file>`` -> ``./<file>`` (CSS/JS live beside ``index.html``)
    * ``/api/openings``  -> ``./openings.json`` (the baked data file)

    Relative paths (not root-absolute) are required so the page resolves its
    assets under a project subpath like ``/<repo>/``.
    """

    html = html.replace('"/static/', '"./')
    html = html.replace("/api/openings", "./openings.json")
    return html


def build(site_dir: Path = SITE_DIR) -> Path:
    """Render the current DB to a static site under ``site_dir``; return it.

    Idempotent: re-running overwrites the generated files in place. Ensures the
    DB schema exists first so a fresh checkout (empty DB) still builds cleanly.
    """

    db.init_db()  # no-op if the schema already exists; keeps builds robust.

    app = create_app()
    app.config.update(TESTING=True)
    client = app.test_client()

    index_resp = client.get("/")
    if index_resp.status_code != 200:
        raise RuntimeError(f"index render failed: HTTP {index_resp.status_code}")
    json_resp = client.get("/api/openings")
    if json_resp.status_code != 200:
        raise RuntimeError(f"openings API failed: HTTP {json_resp.status_code}")

    site_dir.mkdir(parents=True, exist_ok=True)

    (site_dir / "index.html").write_text(
        _relativize(index_resp.get_data(as_text=True)), encoding="utf-8"
    )
    (site_dir / "openings.json").write_bytes(json_resp.get_data())

    for name in STATIC_ASSETS:
        shutil.copyfile(STATIC_SRC / name, site_dir / name)

    return site_dir


def main() -> int:
    site_dir = build()
    files = sorted(p.name for p in site_dir.iterdir() if p.is_file())
    print(f"Static site written to {site_dir}")
    print("Files: " + ", ".join(files))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
