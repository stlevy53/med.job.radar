"""Flask dashboard package.

Exposes :func:`radar.web.app.create_app` at package level for convenience::

    from radar.web import create_app
    app = create_app()
"""

from .app import create_app

__all__ = ["create_app"]
