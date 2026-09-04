"""Weekly/biweekly route generation for field reps.

v1 heuristic, matching the sponsor's stated workflow ("someone spends 30
minutes to generate routes for the next 1-2 weeks"):

1. Decide which accounts are "due" for a visit this period, based on the
   visit frequency implied by their current recommendation category
   (e.g. a high performer flagged `increase_frequency` is due weekly; a
   `review`-flagged account is due much less often).
2. Order each rep's due stops with a nearest-neighbor heuristic starting
   from the home base.

This is NOT a true shortest-route solver -- that needs real road-network
data (drive times, one-ways, etc.) that isn't available yet. Nearest-
neighbor by straight-line distance is a reasonable, explainable v1 given
the semester's scope; swapping in a real routing API later only requires
replacing `_nearest_neighbor_order`.
"""

import math
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.models import Account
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
EARTH_RADIUS_MILES = 3958.8


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Straight-line distance between two points, in miles."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(a))


def _nearest_neighbor_order(stops: list[dict]) -> list[dict]:
    remaining = stops.copy()
    ordered: list[dict] = []
    current_lat, current_lon = HOME_BASE_LAT, HOME_BASE_LON

    while remaining:
        remaining.sort(
            key=lambda s: haversine_miles(current_lat, current_lon, s["latitude"], s["longitude"])
        )
        next_stop = remaining.pop(0)
        distance = haversine_miles(
            current_lat, current_lon, next_stop["latitude"], next_stop["longitude"]
        )
        next_stop["distance_from_previous_miles"] = round(distance, 1)
        ordered.append(next_stop)
        current_lat, current_lon = next_stop["latitude"], next_stop["longitude"]

    for i, stop in enumerate(ordered, start=1):
        stop["stop_order"] = i

    return ordered


def generate_routes(
    db: Session, as_of: date | None = None, planning_days: int = 7
) -> dict[str, list[dict]]:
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

    return {rep_name: _nearest_neighbor_order(stops) for rep_name, stops in routes.items()}
