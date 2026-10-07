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

    For one pair, this is fine. For ordering a whole route, don't call
    this per-pair in a loop -- see get_travel_distances_miles_batch.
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


def get_route_geometry(
    coords: list[tuple[float, float]], client: httpx.Client | None = None
) -> list[tuple[float, float]] | None:
    """The actual road-following path through an ordered list of (lat, lon)
    waypoints (home base, then each stop in visit order), via a single
    OSRM /route request covering every waypoint at once.

    This is for drawing the route on a map -- routing.py's nearest-
    neighbor ordering doesn't need this, only the distances from
    get_travel_distances_miles_batch. Without it, RouteMap.tsx could only
    draw straight lines stop-to-stop, which regularly cuts through
    buildings/fields/lakes instead of showing the road actually driven.

    Returns None (not a straight-line fallback) on any failure, so the
    frontend's existing straight-line-polyline behavior stays the fallback
    -- a route that's slightly wrong-looking is fine; a fabricated "road"
    that isn't real driving geometry would be worse than just not drawing
    one.
    """
    if len(coords) < 2:
        return None

    try:
        coord_str = ";".join(f"{lon},{lat}" for lat, lon in coords)
        url = f"{settings.osrm_base_url}/route/v1/driving/{coord_str}"
        params = {"overview": "full", "geometries": "geojson"}

        if client is not None:
            response = client.get(url, params=params)
        else:
            with httpx.Client(timeout=OSRM_TIMEOUT_SECONDS) as temp_client:
                response = temp_client.get(url, params=params)
        response.raise_for_status()
        data = response.json()
        # GeoJSON coordinates are [lon, lat]; flip to (lat, lon) to match
        # every other coordinate pair in this codebase.
        return [(lat, lon) for lon, lat in data["routes"][0]["geometry"]["coordinates"]]
    except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError):
        return None


def get_route_with_legs(
    coords: list[tuple[float, float]], client: httpx.Client | None = None
) -> dict | None:
    """Like get_route_geometry, plus the driving distance of each leg
    (waypoint i to i+1), from the same single /route request -- what a
    saved route plan needs to show per-stop miles and a total without a
    second round-trip. `leg_miles` has len(coords) - 1 entries.

    Returns None on any failure, same as get_route_geometry; callers fall
    back to straight-line legs themselves.
    """
    if len(coords) < 2:
        return None

    try:
        coord_str = ";".join(f"{lon},{lat}" for lat, lon in coords)
        url = f"{settings.osrm_base_url}/route/v1/driving/{coord_str}"
        params = {"overview": "full", "geometries": "geojson"}

        if client is not None:
            response = client.get(url, params=params)
        else:
            with httpx.Client(timeout=OSRM_TIMEOUT_SECONDS) as temp_client:
                response = temp_client.get(url, params=params)
        response.raise_for_status()
        route = response.json()["routes"][0]
        leg_miles = [leg["distance"] / METERS_PER_MILE for leg in route["legs"]]
        if len(leg_miles) != len(coords) - 1:
            raise ValueError("unexpected /route legs shape")
        return {
            "geometry": [(lat, lon) for lon, lat in route["geometry"]["coordinates"]],
            "leg_miles": leg_miles,
        }
    except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError):
        return None


def get_travel_distances_miles_batch(
    origin_lat: float,
    origin_lon: float,
    destinations: list[tuple[float, float]],
    client: httpx.Client | None = None,
) -> list[float]:
    """Real driving distance from one origin to many (lat, lon)
    destinations, via a single OSRM /table request instead of one
    /route request per destination.

    This exists because of a real bug: routing.py's nearest-neighbor
    sort calls a distance function once per remaining candidate on
    every iteration, which is O(n^2) pairs for n stops. With OSRM
    actually reachable (not falling back), each of those was a real
    network round-trip -- a 14-day route with ~50 due stops took over
    two minutes before this fix. /table answers "distance from this one
    point to all of these" in one request, so the whole nearest-
    neighbor construction becomes O(n) requests instead of O(n^2).

    Two bugs found and fixed together here, since the second was hiding
    behind the first: OSRM's /table endpoint only returns *durations* by
    default, not distances -- `annotations=distance` must be requested
    explicitly, or `data["distances"]` KeyErrors on every call. That
    exception was being swallowed by the fallback below, so this was
    silently computing haversine for every stop even with OSRM fully up
    and reachable -- the "real driving distance" feature had never
    actually taken effect. And each of those failed attempts still paid
    a real network round-trip first. Caught by actually timing a real
    multi-rep request end-to-end, not just unit tests with mocked
    responses (which had encoded the same wrong assumption).

    Accepts an optional shared `client` so a caller doing many of these
    in a row (routing.py's nearest-neighbor loop) can reuse one
    connection instead of paying setup cost on every single call; falls
    back to a short-lived client if none is given.

    Falls back to haversine for every pair on any failure, same as
    get_travel_distance_miles.
    """
    if not destinations:
        return []

    try:
        coords = [(origin_lat, origin_lon), *destinations]
        coord_str = ";".join(f"{lon},{lat}" for lat, lon in coords)
        dest_indices = ";".join(str(i) for i in range(1, len(coords)))
        params = {"sources": "0", "destinations": dest_indices, "annotations": "distance"}
        url = f"{settings.osrm_base_url}/table/v1/driving/{coord_str}"

        if client is not None:
            response = client.get(url, params=params)
        else:
            with httpx.Client(timeout=OSRM_TIMEOUT_SECONDS) as temp_client:
                response = temp_client.get(url, params=params)
        response.raise_for_status()
        data = response.json()
        meters_row = data["distances"][0]
        if len(meters_row) != len(destinations):
            raise ValueError("unexpected /table response shape")
        return [m / METERS_PER_MILE for m in meters_row]
    except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError):
        return [haversine_miles(origin_lat, origin_lon, lat, lon) for lat, lon in destinations]
