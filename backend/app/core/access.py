"""Who may bring data into this server (see Settings.allow_data_imports).

There is no login yet, so the guard is about where the server runs: a
local database (a developer's machine, or Keel Farms' own office machine)
takes imports; the public demo, whose database is hosted, doesn't.
"""

from urllib.parse import urlparse

from fastapi import HTTPException

from app.core.config import settings

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "db"}  # "db" = the docker-compose service


def is_local_database(url: str) -> bool:
    host = urlparse(url.replace("+psycopg", "")).hostname
    return url.startswith("sqlite") or host in LOCAL_HOSTS


def data_imports_allowed() -> bool:
    if settings.allow_data_imports is not None:
        return settings.allow_data_imports
    return is_local_database(settings.database_url)


def require_data_imports() -> None:
    """FastAPI dependency for routes that bring in data from files or
    outside sources."""
    if not data_imports_allowed():
        raise HTTPException(
            status_code=403,
            detail="Imports are turned off on this public demo -- it only shows sample data.",
        )
