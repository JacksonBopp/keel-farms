"""Distance between two points, two ways.

- `haversine_miles`: straight-line ("as the crow flies") distance. Cheap,
  no external dependency, always available. Appropriate for proximity
  *signals* where exact road distance doesn't matter (e.g.
  prospecting.py's "is there a high performer nearby" radius check).

- `get_travel_distance_miles`: real driving distance via a self-hosted
  OSRM instance (see docker-compose.yml). Used for route ordering,
  where straight-line distance can meaningfully misorder stops (a lake
  or highway can make two "close" points a long drive apart). Falls
  back to `haversine_miles` if OSRM isn't reachable -- e.g. a teammate
  who hasn't run the OSRM data-prep step yet still gets a working
  (just less precise) Routes tab instead of a broken one.

Swapping to a hosted provider later (Google, Mapbox) only requires
changing get_travel_distance_miles's implementation; callers (routing.py)
are unaffected.
"""

import math
import time

import httpx

from app.core.config import settings

EARTH_RADIUS_MILES = 3958.8
METERS_PER_MILE = 1609.344
OSRM_TIMEOUT_SECONDS = 2.0
OSRM_AVAILABILITY_TIMEOUT_SECONDS = 1.0
# On at least this Windows dev environment, connecting to an unbound
# localhost port doesn't fail fast (near-instant ECONNREFUSED) -- it
# takes close to the full timeout. Caching the availability result
# means only the first check after a cold start (or after the cache
# expires) pays that cost; every request in between is instant.
OSRM_AVAILABILITY_CACHE_SECONDS = 30.0

_availability_cache: tuple[float, bool] | None = None


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Straight-line distance between two points, in miles."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(a))


def is_osrm_available() -> bool:
    """Meant to be called once per route/request -- NOT per pairwise
    distance comparison. get_travel_distance_miles already falls back
    safely on its own, but checking availability once up front lets
    callers doing many comparisons (e.g. the O(n^2) nearest-neighbor
    sort in routing.py) skip the network entirely instead of retrying a
    dead connection on every comparison. Result is cached briefly (see
    OSRM_AVAILABILITY_CACHE_SECONDS) so repeated requests don't each
    re-pay the check's cost.
    """
    global _availability_cache
    now = time.monotonic()
    if _availability_cache is not None:
        checked_at, result = _availability_cache
        if now - checked_at < OSRM_AVAILABILITY_CACHE_SECONDS:
            return result

    try:
        with httpx.Client(timeout=OSRM_AVAILABILITY_TIMEOUT_SECONDS) as client:
            response = client.get(f"{settings.osrm_base_url}/route/v1/driving/0,0;0.01,0.01")
            result = response.status_code == 200
    except httpx.HTTPError:
        result = False

    _availability_cache = (now, result)
    return result


def get_travel_distance_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Real driving distance via OSRM. Falls back to straight-line
    distance on any failure (OSRM not running, no route found, etc.)
    rather than raising -- routing should degrade, not break.
    """
    try:
        with httpx.Client(timeout=OSRM_TIMEOUT_SECONDS) as client:
            response = client.get(
                f"{settings.osrm_base_url}/route/v1/driving/{lon1},{lat1};{lon2},{lat2}",
                params={"overview": "false"},
            )
            response.raise_for_status()
            data = response.json()
            meters = data["routes"][0]["distance"]
            return meters / METERS_PER_MILE
    except (httpx.HTTPError, KeyError, IndexError, ValueError):
        return haversine_miles(lat1, lon1, lat2, lon2)
