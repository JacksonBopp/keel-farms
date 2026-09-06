"""Address -> coordinates, via OpenStreetMap's public Nominatim service.

This is the first *in-app* geocoding -- the home base address
(app/core/constants.py) was geocoded once, manually, outside the app,
since it's a single fixed value. Data sources that import many addresses
(app/services/data_sources.py's Florida ABT importer) need to do this
repeatedly, so it lives here instead.

Nominatim's usage policy caps free use at ~1 request/second and requires
a descriptive User-Agent identifying the application -- both matter here
since this runs against real addresses in bulk (bounded per-refresh, see
data_sources.py's MAX_NEW_RECORDS_PER_REFRESH), not a one-off lookup.
This only ever sends a public street address to a public geocoding
service -- not Keel Farms account/sales data -- so it's a materially
different privacy question than the OSRM/Ollama self-hosting decisions
made elsewhere in this project.
"""

import time

import httpx

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_USER_AGENT = "keel-farms-capstone-prototype (USF CIS-4910 student project)"
NOMINATIM_MIN_INTERVAL_SECONDS = 1.0
GEOCODE_TIMEOUT_SECONDS = 5.0

_last_request_at: float | None = None


def _respect_rate_limit() -> None:
    global _last_request_at
    if _last_request_at is not None:
        elapsed = time.monotonic() - _last_request_at
        if elapsed < NOMINATIM_MIN_INTERVAL_SECONDS:
            time.sleep(NOMINATIM_MIN_INTERVAL_SECONDS - elapsed)
    _last_request_at = time.monotonic()


def geocode_address(
    address: str, city: str, state: str = "FL", client: httpx.Client | None = None
) -> tuple[float, float] | None:
    """Returns (lat, lon) for a street address, or None if it couldn't be
    geocoded (not found, request failed, malformed response) -- callers
    should skip the record rather than guess at a location.
    """
    _respect_rate_limit()

    params = {
        "q": f"{address}, {city}, {state}",
        "format": "json",
        "limit": "1",
        "countrycodes": "us",
    }
    headers = {"User-Agent": NOMINATIM_USER_AGENT}

    try:
        if client is not None:
            response = client.get(NOMINATIM_URL, params=params, headers=headers)
        else:
            with httpx.Client(timeout=GEOCODE_TIMEOUT_SECONDS) as temp_client:
                response = temp_client.get(NOMINATIM_URL, params=params, headers=headers)
        response.raise_for_status()
        results = response.json()
        if not results:
            return None
        return float(results[0]["lat"]), float(results[0]["lon"])
    except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError):
        return None
