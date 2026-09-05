"""Weekly/biweekly route generation for field reps.

v1 heuristic, matching the sponsor's stated workflow ("someone spends 30
minutes to generate routes for the next 1-2 weeks"):

1. Decide which accounts are "due" for a visit this period, based on the
   visit frequency implied by their current recommendation category
   (e.g. a high performer flagged `increase_frequency` is due weekly; a
   `review`-flagged account is due much less often).
2. Order each rep's due stops with a nearest-neighbor heuristic starting
   from the home base.

Route ordering uses real driving distance (via a self-hosted OSRM
instance, see docker-compose.yml) when available, falling back to
straight-line distance otherwise -- see app.services.distance. Nearest-
neighbor is still a heuristic, not a true shortest-route solver, but it
now orders stops by actual roads instead of "as the crow flies," which
matters wherever a lake, highway, or river makes two straight-line-close
points a long drive apart.
"""

from datetime import date, datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.models import Account
from app.services.distance import (
    OSRM_TIMEOUT_SECONDS,
    get_route_geometry,
    get_travel_distances_miles_batch,
    haversine_miles,
    is_osrm_available,
)
from app.services.recommendation import recommend_daily_assignments

# How often an account should be visited, in days, based on its current
# recommendation category. Accounts flagged for review are deprioritized
# (visited less) rather than dropped outright -- a manager should decide
# whether to actually cut them.
VISIT_INTERVAL_DAYS = {
    "increase_frequency": 7,
    "maintain": 14,
    "below_target": 14,
    "review": 30,
}
DEFAULT_INTERVAL_DAYS = 14  # accounts with no recent recommendation data


def _nearest_neighbor_order(
    stops: list[dict], use_osrm: bool, client: httpx.Client | None
) -> list[dict]:
    remaining = stops.copy()
    ordered: list[dict] = []
    current_lat, current_lon = HOME_BASE_LAT, HOME_BASE_LON

    while remaining:
        destinations = [(s["latitude"], s["longitude"]) for s in remaining]
        # One batched request per iteration (distances from the current
        # point to every remaining candidate at once), not one request
        # per candidate -- see get_travel_distances_miles_batch's
        # docstring for why that distinction matters at real scale. The
        # shared `client` (one per generate_routes call, across all reps)
        # avoids paying connection setup on every one of these calls too.
        if use_osrm:
            distances = get_travel_distances_miles_batch(
                current_lat, current_lon, destinations, client=client
            )
        else:
            distances = [haversine_miles(current_lat, current_lon, lat, lon) for lat, lon in destinations]

        best_index = min(range(len(remaining)), key=lambda i: distances[i])
        next_stop = remaining.pop(best_index)
        next_stop["distance_from_previous_miles"] = round(distances[best_index], 1)
        ordered.append(next_stop)
        current_lat, current_lon = next_stop["latitude"], next_stop["longitude"]

    for i, stop in enumerate(ordered, start=1):
        stop["stop_order"] = i

    return ordered


def _build_rep_route(stops: list[dict], use_osrm: bool, client: httpx.Client | None) -> dict:
    """Order a rep's due stops, then (when OSRM is available) fetch the
    actual road-following path through them for the map -- see
    get_route_geometry's docstring for why this is a separate, best-effort
    call rather than part of the ordering logic above.
    """
    ordered = _nearest_neighbor_order(stops, use_osrm, client)

    route_geometry = None
    if use_osrm and ordered:
        waypoints = [(HOME_BASE_LAT, HOME_BASE_LON)] + [(s["latitude"], s["longitude"]) for s in ordered]
        geometry = get_route_geometry(waypoints, client=client)
        if geometry is not None:
            route_geometry = [[lat, lon] for lat, lon in geometry]

    return {"stops": ordered, "route_geometry": route_geometry}


def generate_routes(
    db: Session, as_of: date | None = None, planning_days: int = 7
) -> dict[str, dict]:
    """Accounts whose next scheduled visit falls within the upcoming
    planning window (default 7 days), matching the sponsor's "generate
    routes for the next 1-2 weeks" workflow -- not just accounts that are
    already overdue as of today.
    """
    if planning_days <= 0:
        raise ValueError("planning_days must be positive")

    as_of = as_of or datetime.now(tz=timezone.utc).date()
    planning_end = as_of + timedelta(days=planning_days)

    # Recommendation categories are computed from the trailing 90-day
    # window; accounts with no visits in that window won't appear here,
    # but may still be "due" below based on their full visit history --
    # that's intentional, since a long-neglected account still needs a
    # routing decision even though there's no recent data to rank it on.
    recommendations = {r["account_id"]: r for r in recommend_daily_assignments(db, as_of=as_of)}
    accounts = db.execute(select(Account)).scalars().all()

    # Checked once per request, not once per pairwise comparison -- see
    # is_osrm_available's docstring.
    use_osrm = is_osrm_available()

    routes: dict[str, list[dict]] = {}

    for account in accounts:
        rec = recommendations.get(account.id)
        recommendation_key = rec["recommendation"] if rec else None
        interval_days = VISIT_INTERVAL_DAYS.get(recommendation_key, DEFAULT_INTERVAL_DAYS)

        if account.visits:
            last_visit_date = max(v.visit_date for v in account.visits)
            days_since = (as_of - last_visit_date).days
            due_date = last_visit_date + timedelta(days=interval_days)
        else:
            days_since = None  # never visited -- always due
            due_date = as_of

        if due_date > planning_end:
            continue

        overdue_days = (as_of - due_date).days
        if days_since is None:
            reason = "Never visited -- add to route."
        elif overdue_days > 0:
            reason = (
                f"Overdue by {overdue_days} days (last visited {days_since} days ago, "
                f"due every {interval_days} days)."
            )
        else:
            reason = (
                f"Coming due in {-overdue_days} days (last visited {days_since} days ago, "
                f"due every {interval_days} days)."
            )

        routes.setdefault(account.rep.name, []).append(
            {
                "account_id": account.id,
                "account_name": account.name,
                "city": account.city,
                "latitude": account.latitude,
                "longitude": account.longitude,
                "days_since_last_visit": days_since,
                "recommendation": recommendation_key or "no_recent_data",
                "reason": reason,
            }
        )

    if not use_osrm:
        return {
            rep_name: _build_rep_route(stops, use_osrm, client=None)
            for rep_name, stops in routes.items()
        }

    # One shared connection across every rep's nearest-neighbor
    # construction (and route-geometry fetch) in this request, not one
    # per OSRM call -- see get_travel_distances_miles_batch's docstring.
    with httpx.Client(timeout=OSRM_TIMEOUT_SECONDS) as client:
        return {
            rep_name: _build_rep_route(stops, use_osrm, client=client)
            for rep_name, stops in routes.items()
        }
