"""Who may bring data into this server (see Settings.allow_data_imports).

Keel Farms runs the app locally without application sign-in. By default,
imports are enabled for a local database and disabled for a hosted database.
The public demo uses a hosted database with synthetic data.
"""

from ipaddress import IPv6Address, ip_address
from urllib.parse import urlparse

from fastapi import HTTPException, Request

from app.core.config import settings

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "db"}  # "db" = the docker-compose service


def is_loopback_request(request: Request) -> bool:
    """Require a loopback peer and an allowed Host for the office API."""
    if request.client is None:
        return False
    try:
        peer = ip_address(request.client.host)
        host = request.url.hostname
    except ValueError:
        return False
    if isinstance(peer, IPv6Address) and peer.ipv4_mapped is not None:
        peer = peer.ipv4_mapped
    return peer.is_loopback and host in {"localhost", "127.0.0.1", "::1"}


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
