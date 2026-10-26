"""Prospects on the way: new accounts a rep could drop in on during a day
they're already driving, for almost no extra miles.

The prospect list (prospecting.score_prospects) says which licensed stores
are worth pursuing; the plan says where each rep will be each day. Put
together, the cheapest growth is a prospect a few hundred yards off a road
the rep is already on. For each day this finds the prospects whose detour
-- the extra miles to stop there between two consecutive points of the
day's out-and-back trip from Keel Farms -- is small, and keeps the best few.

Distances are straight-line, like the rest of prospecting: this is a
"worth a look" signal over thousands of prospects, not route ordering, so
an OSRM call per prospect and leg isn't worth it.
"""

import math
from itertools import pairwise

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.services.distance import haversine_miles
from app.services.prospecting import TIER_ORDER

MAX_DETOUR_MILES = 2.0
PER_DAY = 3

_MILES_PER_DEGREE_LAT = 69.0
_MILES_PER_DEGREE_LON = 69.0 * math.cos(math.radians(HOME_BASE_LAT))  # fine within a ~100mi region

LatLon = tuple[float, float]


def detour(points: list[LatLon], lat: float, lon: float, legs: list[int] | None = None) -> tuple[float, int]:
    """(extra miles, leg) for the cheapest place to fit (lat, lon) into the
    route through `points`: leg i runs from points[i] to points[i + 1].
    `legs` limits the search to those legs (default: all of them)."""
    best = (math.inf, -1)
    for i in range(len(points) - 1) if legs is None else legs:
        (a_lat, a_lon), (b_lat, b_lon) = points[i], points[i + 1]
        extra = (
            haversine_miles(a_lat, a_lon, lat, lon)
            + haversine_miles(lat, lon, b_lat, b_lon)
            - haversine_miles(a_lat, a_lon, b_lat, b_lon)
        )
        if extra < best[0]:
            best = (extra, i)
    return best


def _leg_boxes(points: list[LatLon], max_detour: float) -> list[tuple[float, float, float, float]]:
    """A box around each leg that holds every point within max_detour of it.
    Such points lie in an ellipse with the leg's ends as foci; the box is
    the ends' box widened by the ellipse's semi-minor axis plus half the
    detour, a cheap test that rules out most prospects before any trig."""
    boxes = []
    for (a_lat, a_lon), (b_lat, b_lon) in pairwise(points):
        leg = haversine_miles(a_lat, a_lon, b_lat, b_lon)
        pad = math.sqrt(max_detour * (2 * leg + max_detour)) / 2 + max_detour / 2
        dlat, dlon = pad / _MILES_PER_DEGREE_LAT, pad / _MILES_PER_DEGREE_LON
        boxes.append((min(a_lat, b_lat) - dlat, max(a_lat, b_lat) + dlat, min(a_lon, b_lon) - dlon, max(a_lon, b_lon) + dlon))
    return boxes


def _can_drop_in(prospect: dict) -> bool:
    # A chain Keel Farms isn't in yet decides at its corporate office, so a
    # rep walking into one store can't make that sale.
    return not (prospect["chain"] and prospect["tier"] == "low_signal")


def prospects_on_the_way(
    scored: list[dict],
    days: list[tuple[str, list[LatLon]]],
    max_detour: float = MAX_DETOUR_MILES,
    per_day: int = PER_DAY,
) -> dict[str, list[dict]]:
    """For each day (key, its stops in driving order), the best prospects
    within max_detour extra miles of that day's trip from Keel Farms and
    back. A prospect is offered on only one day -- the one where it costs
    the fewest extra miles -- so a rep isn't sent to the same store twice.

    Each result is the scored prospect plus `extra_miles` and `after_stop`:
    the stop number it fits after (0 = on the way out from Keel Farms; the
    day's last stop number = on the way back)."""
    home = (HOME_BASE_LAT, HOME_BASE_LON)
    routes = {key: [home, *stops, home] for key, stops in days if stops}
    boxes = {key: _leg_boxes(points, max_detour) for key, points in routes.items()}

    best_day: dict[int, tuple[float, str, int]] = {}
    candidates = [p for p in scored if _can_drop_in(p)]
    for key, points in routes.items():
        legs = boxes[key]
        lat_lo, lat_hi = min(b[0] for b in legs), max(b[1] for b in legs)
        lon_lo, lon_hi = min(b[2] for b in legs), max(b[3] for b in legs)
        for p in candidates:
            lat, lon = p["latitude"], p["longitude"]
            if not (lat_lo <= lat <= lat_hi and lon_lo <= lon <= lon_hi):
                continue
            # Only a leg whose box holds the prospect can be within max_detour.
            near_legs = [i for i, b in enumerate(legs) if b[0] <= lat <= b[1] and b[2] <= lon <= b[3]]
            if not near_legs:
                continue
            extra, leg = detour(points, lat, lon, near_legs)
            if extra <= max_detour and extra < best_day.get(p["prospect_id"], (math.inf,))[0]:
                best_day[p["prospect_id"]] = (extra, key, leg)

    by_id = {p["prospect_id"]: p for p in candidates}
    found: dict[str, list[dict]] = {key: [] for key, _ in days}
    for prospect_id, (extra, key, leg) in best_day.items():
        found[key].append({**by_id[prospect_id], "extra_miles": round(extra, 1), "after_stop": leg})

    def rank(p: dict) -> tuple:
        return (TIER_ORDER[p["tier"]], 0 if p["chain"] and p["tier"] == "high_potential" else 1, p["extra_miles"], p["name"])

    return {key: sorted(found[key], key=rank)[:per_day] for key in found}
