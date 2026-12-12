"""Reusable scraping infrastructure for Med Job Radar.

Concrete scrapers subclass :class:`BaseScraper` and implement
:meth:`BaseScraper.scrape`, returning a list of normalized opening dicts (see
:data:`radar.models.NORMALIZED_FIELDS` / :class:`radar.models.NormalizedOpening`).

``BaseScraper` provides the shared plumbing every scraper needs:

* a shared :class:`requests.Session` with a descriptive User-Agent;
* per-domain ``robots.txt`` checking (cached in memory);
* per-domain rate limiting (configurable min delay between hits to a host);
* on-disk response caching under ``data/cache/`` with a TTL (+ force refresh);
* retries with exponential backoff (via :mod:`tenacity`) on transient errors.

Scrapers register themselves with the :func:`register_scraper` decorator so the
pipeline can discover and instantiate them via :func:`get_scrapers`.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests
from tenacity import (
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

# --------------------------------------------------------------------------- #
# Defaults
# --------------------------------------------------------------------------- #
USER_AGENT = "Med-Job-Radar/1.0 (+https://github.com/stlevy53/med.job.radar)"
DEFAULT_RATE_LIMIT_SECONDS = 2.0
DEFAULT_CACHE_TTL_SECONDS = 6 * 60 * 60  # 6 hours
DEFAULT_CACHE_DIR = Path("data/cache")
DEFAULT_TIMEOUT = 30
DEFAULT_MAX_ATTEMPTS = 4

#: HTTP status codes worth retrying (transient server/throttle errors).
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


class TransientHTTPError(Exception):
    """Raised for retryable HTTP responses so tenacity re-attempts them."""


# --------------------------------------------------------------------------- #
# Shared, process-wide state (safe across scraper instances / threads)
# --------------------------------------------------------------------------- #
_session_lock = threading.Lock()
_shared_session: Optional[requests.Session] = None

_robots_lock = threading.Lock()
_robots_cache: dict[str, Optional[RobotFileParser]] = {}

_ratelimit_lock = threading.Lock()
_last_request_at: dict[str, float] = {}


def get_shared_session() -> requests.Session:
    """Return the process-wide :class:`requests.Session` (created on first use)."""

    global _shared_session
    with _session_lock:
        if _shared_session is None:
            sess = requests.Session()
            sess.headers.update({"User-Agent": USER_AGENT})
            _shared_session = sess
        return _shared_session


# --------------------------------------------------------------------------- #
# Scraper registry
# --------------------------------------------------------------------------- #
_SCRAPER_REGISTRY: dict[str, type["BaseScraper"]] = {}


def register_scraper(cls: type["BaseScraper"]) -> type["BaseScraper"]:
    """Class decorator that registers a scraper under its ``name``.

    Usage::

        @register_scraper
        class PublicSafetyTestingScraper(BaseScraper):
            name = "public_safety_testing"
            ...
    """

    name = getattr(cls, "name", None)
    if not name:
        raise ValueError(f"{cls.__name__} must set a non-empty class attribute 'name'")
    if name in _SCRAPER_REGISTRY and _SCRAPER_REGISTRY[name] is not cls:
        raise ValueError(f"Duplicate scraper name registered: {name!r}")
    _SCRAPER_REGISTRY[name] = cls
    return cls


def get_scraper_classes() -> dict[str, type["BaseScraper"]]:
    """Return a copy of the ``name -> scraper class`` registry."""

    return dict(_SCRAPER_REGISTRY)


def get_scrapers(**kwargs: Any) -> list["BaseScraper"]:
    """Instantiate every registered scraper (passing ``kwargs`` to each).

    The pipeline calls this to discover all scrapers. Note: concrete scraper
    modules must be imported for them to appear here (e.g. importing
    :mod:`radar.scrapers` or the specific module triggers registration).
    """

    return [cls(**kwargs) for cls in _SCRAPER_REGISTRY.values()]


# --------------------------------------------------------------------------- #
# BaseScraper
# --------------------------------------------------------------------------- #
class BaseScraper(ABC):
    """Abstract base class for all scrapers.

    Subclasses must set the class attribute :attr:`name` (registry key /
    ``Opening.source`` value) and implement :meth:`scrape`.

    Args:
        session: Override the shared :class:`requests.Session` (mainly for tests).
        rate_limit: Minimum seconds between requests to the same host.
        cache_ttl: Cache time-to-live in seconds (``0`` disables cache reads).
        cache_dir: Directory for on-disk response cache.
        respect_robots: If ``True`` (default), refuse URLs disallowed by robots.
        force_refresh: If ``True``, always bypass the cache and refetch.
        timeout: Per-request timeout in seconds.
        max_attempts: Max tenacity attempts for transient failures.
    """

    #: Registry key and value stored in ``Opening.source``. Must be set.
    name: str = ""

    #: ``True`` when one scrape returns *every* open posting from this source
    #: (an employer's full job board). The pipeline then marks a posting closed
    #: the first scan it is missing. Keyword-search APIs that return only the
    #: top N matches set this ``False``; their postings close only after going
    #: unseen for :data:`radar.pipeline.PARTIAL_SOURCE_STALE_DAYS` days.
    complete_listing: bool = True

    #: ``True`` for documented, keyed APIs we have a usage agreement with
    #: (USAJobs, Adzuna, JSearch). robots.txt governs crawlers, not API
    #: clients, so these skip the robots check. Everything else respects it.
    official_api: bool = False

    def __init__(
        self,
        session: Optional[requests.Session] = None,
        rate_limit: float = DEFAULT_RATE_LIMIT_SECONDS,
        cache_ttl: int = DEFAULT_CACHE_TTL_SECONDS,
        cache_dir: Path | str = DEFAULT_CACHE_DIR,
        respect_robots: bool = True,
        force_refresh: bool = False,
        timeout: int = DEFAULT_TIMEOUT,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    ) -> None:
        if not self.name:
            raise ValueError(
                f"{type(self).__name__} must set a non-empty class attribute 'name'"
            )
        self.session = session or get_shared_session()
        self.rate_limit = rate_limit
        self.cache_ttl = cache_ttl
        self.cache_dir = Path(cache_dir)
        self.respect_robots = respect_robots
        self.force_refresh = force_refresh
        self.timeout = timeout
        self.max_attempts = max_attempts

    # ---- Public API ---------------------------------------------------- #
    @abstractmethod
    def scrape(self) -> list[dict[str, Any]]:
        """Return a list of normalized opening dicts.

        Each dict must follow :data:`radar.models.NORMALIZED_FIELDS` (a
        :class:`radar.models.NormalizedOpening` converted via ``.to_dict()``
        is the recommended way to produce them).
        """

    def get(self, url: str, force_refresh: Optional[bool] = None) -> str:
        """Fetch ``url`` and return the response body text.

        Honors (in order): on-disk cache (unless bypassed), ``robots.txt``,
        per-host rate limiting, and retries with exponential backoff. Set
        ``force_refresh=True`` to bypass the cache for this call.

        Raises:
            PermissionError: if ``robots.txt`` disallows the URL.
            requests.HTTPError / TransientHTTPError: on exhausted retries.
        """

        bypass = self.force_refresh if force_refresh is None else force_refresh

        if not bypass:
            cached = self._read_cache(url)
            if cached is not None:
                return cached

        if self.respect_robots and not self.can_fetch(url):
            raise PermissionError(f"robots.txt disallows fetching: {url}")

        host = urlparse(url).netloc
        self._respect_rate_limit(host)
        text = self._download(url)
        self._write_cache(url, text)
        return text

    def can_fetch(self, url: str) -> bool:
        """Return whether ``robots.txt`` permits fetching ``url`` for our UA."""

        parser = self._get_robots(url)
        if parser is None:
            # robots.txt missing/unreadable -> default allow (standard practice).
            return True
        return parser.can_fetch(USER_AGENT, url)

    def fetch_json(self, url: str, **kwargs: Any) -> Any:
        """Like :meth:`fetch_text`, returning the parsed JSON body."""

        return json.loads(self.fetch_text(url, **kwargs))

    def fetch_text(
        self,
        url: str,
        *,
        method: str = "GET",
        params: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        json_body: Optional[Any] = None,
        force_refresh: Optional[bool] = None,
    ) -> str:
        """Fetch with custom method/params/headers/body; return the body text.

        Same politeness stack as :meth:`get` (cache, robots unless
        :attr:`official_api`, rate limit, retries). A 429 with a short
        ``Retry-After`` waits that long before retrying. The cache key covers
        method, URL, params and body but never headers, so API keys passed in
        headers are not part of any on-disk file name. Keys passed as query
        params (Adzuna) only appear inside a SHA-256 digest.
        """

        bypass = self.force_refresh if force_refresh is None else force_refresh
        prepared = requests.Request(method.upper(), url, params=params).prepare()
        full_url = prepared.url or url
        cache_key = f"{method.upper()} {full_url} {json.dumps(json_body, sort_keys=True)}"

        if not bypass:
            cached = self._read_cache(cache_key)
            if cached is not None:
                return cached

        if self.respect_robots and not self.official_api and not self.can_fetch(url):
            raise PermissionError(f"robots.txt disallows fetching: {url}")

        self._respect_rate_limit(urlparse(url).netloc)
        retryer = Retrying(
            retry=retry_if_exception_type((requests.RequestException, TransientHTTPError)),
            stop=stop_after_attempt(self.max_attempts),
            wait=wait_exponential(multiplier=1, min=1, max=30),
            reraise=True,
        )

        def _call() -> str:
            resp = self.session.request(
                method.upper(), url, params=params, headers=headers,
                json=json_body, timeout=self.timeout,
            )
            if resp.status_code in RETRYABLE_STATUS:
                retry_after = (getattr(resp, "headers", None) or {}).get("Retry-After", "")
                if resp.status_code == 429 and str(retry_after).isdigit() and int(retry_after) <= 60:
                    time.sleep(int(retry_after))
                raise TransientHTTPError(f"{resp.status_code} for {urlparse(url).netloc}")
            resp.raise_for_status()
            return resp.text

        text = retryer(_call)
        self._write_cache(cache_key, text)
        return text

    # ---- robots.txt ---------------------------------------------------- #
    def _get_robots(self, url: str) -> Optional[RobotFileParser]:
        """Return a cached :class:`RobotFileParser` for the URL's host."""

        parts = urlparse(url)
        host = parts.netloc
        with _robots_lock:
            if host in _robots_cache:
                return _robots_cache[host]

        robots_url = f"{parts.scheme}://{host}/robots.txt"
        parser: Optional[RobotFileParser] = RobotFileParser()
        parser.set_url(robots_url)
        try:
            resp = self.session.get(robots_url, timeout=self.timeout)
            if resp.status_code >= 400:
                parser = None  # treat as absent -> allow
            else:
                parser.parse(resp.text.splitlines())
        except requests.RequestException:
            parser = None

        with _robots_lock:
            _robots_cache[host] = parser
        return parser

    # ---- Rate limiting ------------------------------------------------- #
    def _respect_rate_limit(self, host: str) -> None:
        """Sleep as needed so requests to ``host`` are >= ``rate_limit`` apart."""

        if self.rate_limit <= 0:
            return
        with _ratelimit_lock:
            last = _last_request_at.get(host)
            now = time.monotonic()
            if last is not None:
                wait = self.rate_limit - (now - last)
                if wait > 0:
                    time.sleep(wait)
            _last_request_at[host] = time.monotonic()

    # ---- HTTP download (with retries) ---------------------------------- #
    def _download(self, url: str) -> str:
        """Perform the actual HTTP GET with exponential-backoff retries."""

        retryer = Retrying(
            retry=retry_if_exception_type(
                (requests.RequestException, TransientHTTPError)
            ),
            stop=stop_after_attempt(self.max_attempts),
            wait=wait_exponential(multiplier=1, min=1, max=30),
            reraise=True,
        )
        return retryer(self._do_get, url)

    def _do_get(self, url: str) -> str:
        resp = self.session.get(url, timeout=self.timeout)
        if resp.status_code in RETRYABLE_STATUS:
            raise TransientHTTPError(f"{resp.status_code} for {url}")
        resp.raise_for_status()
        return resp.text

    # ---- On-disk cache ------------------------------------------------- #
    def _cache_path(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.html"

    def _read_cache(self, url: str) -> Optional[str]:
        """Return cached body if present and within TTL, else ``None``."""

        if self.cache_ttl <= 0:
            return None
        path = self._cache_path(url)
        if not path.exists():
            return None
        age = time.time() - path.stat().st_mtime
        if age > self.cache_ttl:
            return None
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            return None

    def _write_cache(self, url: str, text: str) -> None:
        path = self._cache_path(url)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        except OSError:
            # Caching is best-effort; a write failure must not break scraping.
            pass
