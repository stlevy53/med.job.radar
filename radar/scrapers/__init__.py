"""Scrapers package.

Concrete scrapers subclass :class:`radar.scrapers.base.BaseScraper` and
register themselves with the ``@register_scraper`` decorator so the pipeline
can discover and instantiate them.

Importing this package imports every concrete scraper module so their
``@register_scraper`` decorators run and the registry is populated.

Phase 2 of PLAN.md adds one adapter per hiring system (greenhouse, workable,
workday, usajobs, adzuna, neogov, dayforce). Add each new module to the import
list below when it lands.
"""

from . import adzuna, dayforce, greenhouse, jsearch, neogov, usajobs, workable, workday  # noqa: F401

__all__ = ["adzuna", "dayforce", "greenhouse", "jsearch", "neogov", "usajobs", "workable", "workday"]
