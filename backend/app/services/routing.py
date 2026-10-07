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
from app.services.recommendation import recommend_daily_assignments, resolve_visit_interval_days


def _nearest_neighbor_order(
    stops: list[dict],
    use_osrm: bool,
    client: httpx.Client | None,
    start_lat: float = HOME_BASE_LAT,
    start_lon: float = HOME_BASE_LON,
    number_stops: bool = True,
) -> list[dict]:
    """Orders `stops` by nearest-neighbor starting from (start_lat,
    start_lon) -- defaults to the home base for generate_routes()'s normal
    use, but manager_control.py's segment-by-segment reoptimize passes the
    preceding locked stop's coordinates instead, and sets number_stops=
    False so it can renumber once across the whole merged, multi-segment
    list itself rather than per-segment.
    """
    remaining = stops.copy()
    ordered: list[dict] = []
    current_lat, current_lon = start_lat, start_lon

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

    if number_stops:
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


def _due_stop(account: Account, recommendation_key: str | None, as_of: date, planned_visit: date | None) -> dict | None:
    """When `account` is next due and why, as a route-stop dict -- or None
    if it has no standing schedule at all.

    `planned_visit` is for planning a future week: a stop already planned
    in an earlier week's plan counts as a visit on that week's Monday, so
    a weekly account comes due again the following week and a 14-day one
    isn't planned twice. A real visit newer than the planned one wins.
    """
    # on_demand accounts (every recent stop sold zero) have no standing
    # schedule by design -- see recommendation.py. Never auto-route
    # them; a manager adds one only if the customer specifically asks.
    # A manager's pinned override (Specification 3.2.2) can put an
    # on_demand account back on a standing schedule -- see
    # resolve_visit_interval_days's docstring for why the override
    # check has to happen before this on_demand skip, not after.
    if recommendation_key == "on_demand" and account.override_interval_days is None:
        return None
    interval_days = resolve_visit_interval_days(account, recommendation_key)

    last_visit_date = max((v.visit_date for v in account.visits), default=None)
    counts_planned_visit = planned_visit is not None and (last_visit_date is None or planned_visit > last_visit_date)
    if counts_planned_visit:
        last_visit_date = planned_visit

    if last_visit_date is not None:
        days_since = (as_of - last_visit_date).days
        due_date = last_visit_date + timedelta(days=interval_days)
    else:
        days_since = None  # never visited -- always due
        due_date = as_of

    overdue_days = (as_of - due_date).days
    if counts_planned_visit:
        reason = (
            f"Planned for the week of {planned_visit:%b %d}; due again every {interval_days} days."
        )
    elif days_since is None:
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

    return {
        "account_id": account.id,
        "account_name": account.name,
        "city": account.city,
        "latitude": account.latitude,
        "longitude": account.longitude,
        "rep_name": account.rep.name,
        "days_since_last_visit": days_since,
        "due_date": due_date,
        "recommendation": recommendation_key or "no_recent_data",
        "reason": reason,
        "effective_interval_days": interval_days,
        "override_weekday": account.override_weekday,
        "override_weekday_enforced": False,
    }


def due_stops_by_account(
    db: Session, as_of: date, planned_visits: dict[int, date] | None = None
) -> dict[int, dict]:
    """Due information for every routable account with a standing
    schedule, keyed by account id -- whether or not it falls inside any
    particular window. generate_routes() filters this to a window; a
    saved route plan (manager_control.py) also uses it to label its stops
    and flag accounts that have come due since the plan was made.
    """
    planned_visits = planned_visits or {}
    # Recommendation categories are computed from the trailing 90-day
    # window; accounts with no visits in that window won't appear here,
    # but may still be "due" below based on their full visit history --
    # that's intentional, since a long-neglected account still needs a
    # routing decision even though there's no recent data to rank it on.
    recommendations = {r["account_id"]: r for r in recommend_daily_assignments(db, as_of=as_of)}
    # Accounts without a resolved address (real imported data pending
    # geocoding -- see import_mobisoft.py) can't be routed to or plotted;
    # they still show up in the Accounts/Performance tables, just not here.
    accounts = [a for a in db.execute(select(Account)).scalars().all() if a.latitude is not None and a.longitude is not None]

    result: dict[int, dict] = {}
    for account in accounts:
        rec = recommendations.get(account.id)
        stop = _due_stop(account, rec["recommendation"] if rec else None, as_of, planned_visits.get(account.id))
        if stop is not None:
            result[account.id] = stop
    return result


def generate_routes(
    db: Session,
    as_of: date | None = None,
    planning_days: int = 7,
    planned_visits: dict[int, date] | None = None,
) -> dict[str, dict]:
    """Accounts whose next scheduled visit falls within the upcoming
    planning window (default 7 days), matching the sponsor's "generate
    routes for the next 1-2 weeks" workflow -- not just accounts that are
    already overdue as of today.

    `planned_visits` (account id -> date) counts stops already planned in
    earlier weeks as visits -- see _due_stop.
    """
    if planning_days <= 0:
        raise ValueError("planning_days must be positive")

    as_of = as_of or datetime.now(tz=timezone.utc).date()
    planning_end = as_of + timedelta(days=planning_days)

    # Checked once per request, not once per pairwise comparison -- see
    # is_osrm_available's docstring.
    use_osrm = is_osrm_available()

    routes: dict[str, list[dict]] = {}
    for stop in due_stops_by_account(db, as_of, planned_visits).values():
        if stop["due_date"] > planning_end:
            continue
        rep_name = stop.pop("rep_name")
        stop["due_date"] = stop["due_date"].isoformat()
        routes.setdefault(rep_name, []).append(stop)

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
