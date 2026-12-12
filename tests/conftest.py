"""Shared pytest fixtures/helpers for the scraper + normalize tests."""

from __future__ import annotations

from pathlib import Path

import pytest

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> str:
    """Return the text contents of ``tests/fixtures/<name>``."""

    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES_DIR


@pytest.fixture
def departments_yaml() -> str:
    return str(FIXTURES_DIR / "departments_test.yaml")


class FakeGetMixin:
    """Mixin that serves canned fixture HTML from :meth:`get` (no network).

    Subclasses set ``url_map`` (``{url: html}``); an optional ``default_html``
    is returned for unmapped URLs (defaults to raising to surface test gaps).
    """

    url_map: dict[str, str] = {}
    default_html: str | None = None

    def get(self, url: str, force_refresh=None) -> str:  # noqa: D401, ARG002
        if url in self.url_map:
            return self.url_map[url]
        if self.default_html is not None:
            return self.default_html
        raise AssertionError(f"unexpected URL fetched in test: {url}")
