"""
Gunicorn entrypoint.

The production image runs `gunicorn main:app ...`. Keep this thin shim so the
actual FastAPI app can live in `app.py` without changing runtime config.
"""

from app import app  # noqa: F401

