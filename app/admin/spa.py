"""Same-origin static mount for the operator SPA.

The Vite build lands in ``app/admin/static``. Until that directory contains
``index.html`` the mount is skipped so a Python-only boot (no Node build yet)
still serves ``/health`` and ``/admin/*``. No new Python dependencies: Starlette
already ships ``StaticFiles``.
"""

from pathlib import Path

import structlog
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

log = structlog.get_logger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"


def mount_admin_ui(app: FastAPI) -> None:
    """Serve the built SPA at ``/admin-ui/``. No-op if the build is missing."""
    index = STATIC_DIR / "index.html"
    if not index.is_file():
        log.warning("admin_ui.missing_build", path=str(STATIC_DIR))
        return
    app.mount("/admin-ui", StaticFiles(directory=STATIC_DIR, html=True), name="admin-ui")
