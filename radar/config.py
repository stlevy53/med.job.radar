"""Shared configuration loading for Med Job Radar.

Two small helpers used by the pipeline, alerts, and the serve CLI:

* :func:`load_env` — load a project-root ``.env`` file (via python-dotenv).
* :func:`load_settings` — read ``config/settings.yaml`` (falling back to
  ``config/settings.example.yaml``) into a plain dict.

Both are best-effort and never raise if the file is missing so the tool runs
out-of-the-box with zero configuration.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

import yaml

#: Repo root = parent of the ``radar`` package directory.
PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_SETTINGS_PATH = PROJECT_ROOT / "config" / "settings.yaml"
EXAMPLE_SETTINGS_PATH = PROJECT_ROOT / "config" / "settings.example.yaml"

_env_loaded = False


def load_env(path: Optional[Path | str] = None, override: bool = False) -> None:
    """Load environment variables from a ``.env`` file (idempotent).

    Uses python-dotenv when available; silently does nothing if the package or
    the file is absent. Loads at most once per process unless a path is given.
    """

    global _env_loaded
    if path is None and _env_loaded:
        return
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - dotenv is a declared dependency
        return

    env_path = Path(path) if path else PROJECT_ROOT / ".env"
    if env_path.exists():
        load_dotenv(env_path, override=override)
    if path is None:
        _env_loaded = True


def load_settings(path: Optional[Path | str] = None) -> dict[str, Any]:
    """Return the parsed settings dict, or ``{}`` when no file exists.

    Resolution order when ``path`` is not given: ``config/settings.yaml`` then
    ``config/settings.example.yaml`` (so a fresh checkout still has sane
    defaults). A malformed file yields ``{}`` rather than raising.
    """

    candidates: list[Path]
    if path is not None:
        candidates = [Path(path)]
    else:
        candidates = [DEFAULT_SETTINGS_PATH, EXAMPLE_SETTINGS_PATH]

    for candidate in candidates:
        if candidate.exists():
            try:
                with candidate.open("r", encoding="utf-8") as fh:
                    data = yaml.safe_load(fh)
                return data or {}
            except (OSError, yaml.YAMLError):
                return {}
    return {}


def env(name: str, default: Optional[str] = None) -> Optional[str]:
    """Return an environment variable, treating empty strings as unset."""

    value = os.environ.get(name)
    if value is None or value == "":
        return default
    return value


def env_bool(name: str, default: bool = False) -> bool:
    """Parse a boolean environment variable (``1/true/yes/on``)."""

    value = env(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}
