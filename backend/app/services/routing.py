"""Weekly/biweekly route generation for field reps.

v1 heuristic, matching the sponsor's stated workflow ("someone spends 30
minutes to generate routes for the next 1-2 weeks"):

1. Decide which accounts are "due" for a visit this period, based on the
   visit frequency implied by their current recommendation category
   (e.g. a high performer flagged `increase_frequency` is due weekly; a
   `review`-flagged account is due much less often).
2. Drop accounts outside the service radius, split each rep's due stops
   into geographic days (sweep by direction from the home base), and
   order each day with a nearest-neighbor heuristic from the home base.

Route ordering uses real driving distance (via a self-hosted OSRM
instance, see docker-compose.yml) when available, falling back to
straight-line distance otherwise -- see app.services.distance. Nearest-
neighbor is still a heuristic, not a true shortest-route solver, but it
now orders stops by actual roads instead of "as the crow flies," which
matters wherever a lake, highway, or river makes two straight-line-close
points a long drive apart.
"""

import itertools
import math
from datetime import date, datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.models import Account, UnscheduledReason
from app.services.arrival import (
    arrivals,
    blocked_on,
    clock_label,
    receiving_window,
    restrictions_of,
    too_late,
    window_label,
)
from app.services.distance import (
    OSRM_TIMEOUT_SECONDS,
    get_route_geometry,
    get_travel_distances_miles_batch,
    haversine_miles,
    is_osrm_available,
)
from app.services.grading import POLICY as GRADING_POLICY
from app.services.grading import AccountGrade, grade_all_accounts, resolve_visit_interval_days
from app.services.policy import ROUTING_POLICY
from app.services.recommendation import recommend_daily_assignments
from app.services.rep_schedule import DEFAULT_SCHEDULE, WEEKDAY_NAMES, RepSchedule, rep_schedules
from app.services.reps import days_off_by_rep

# Both values are set in routing_policy.json (S-N6.3).
# Real Mobisoft history: reps regularly run day trips out to ~75 miles
# (Sarasota, Venice, Sebring), but every account beyond ~80 miles
# (Jacksonville, Gainesville, Tallahassee, Estero...) was visited only once
# or twice -- a one-off trip or a phoned-in order, not a standing route.
SERVICE_RADIUS_MILES = ROUTING_POLICY.service_radius_miles
# A Sarasota day trip is ~130 straight-line miles round trip; past ~160
# a day's stops are in different parts of the state and should be split.
MAX_DAY_LOOP_MILES = ROUTING_POLICY.max_day_loop_miles


def _bearing_from_home(stop: dict) -> float:
    dlat = stop["latitude"] - HOME_BASE_LAT
    dlon = (stop["longitude"] - HOME_BASE_LON) * math.cos(math.radians(HOME_BASE_LAT))
    return math.atan2(dlon, dlat) % (2 * math.pi)


def _split_into_days(stops: list[dict], days: int, stops_per_day: int) -> list[list[dict]]:
    """Sweep heuristic: sort stops by compass direction from the home
    base and cut that circle into `days` slices, so each day is one
    out-and-back trip in one direction (the Sarasota day, the Lakeland
    day...) instead of zigzagging across the whole territory.

    The cuts go where the directions are furthest apart (minimum total
    angular spread per day, by a small DP), so a natural cluster isn't
    split just to even out day sizes -- capped so no day runs much past
    a normal day's stop count.
    """
    if days <= 1 or len(stops) <= 1:
        return [stops]
    ordered = sorted(stops, key=_bearing_from_home)
    bearings = [_bearing_from_home(s) for s in ordered]
    n = len(ordered)
    # Start the sweep just after the widest empty gap, then unwrap so
    # bearings increase monotonically along the sweep.
    gaps = [(bearings[(i + 1) % n] - bearings[i]) % (2 * math.pi) for i in range(n)]
    start = (max(range(n), key=lambda i: gaps[i]) + 1) % n
    ordered = ordered[start:] + ordered[:start]
    bearings = bearings[start:] + [b + 2 * math.pi for b in bearings[:start]]

    days = min(days, n)
    cap = max(stops_per_day, math.ceil(n / days))
    inf = float("inf")
    # best[d][j]: min total spread covering the first j stops with d days.
    best = [[inf] * (n + 1) for _ in range(days + 1)]
    cut = [[0] * (n + 1) for _ in range(days + 1)]
    best[0][0] = 0.0
    for d in range(1, days + 1):
        for j in range(1, n + 1):
            for i in range(max(0, j - cap), j):
                if best[d - 1][i] == inf:
                    continue
                cost = best[d - 1][i] + (bearings[j - 1] - bearings[i])
                if cost < best[d][j]:
                    best[d][j], cut[d][j] = cost, i

    chunks, j = [], n
    for d in range(days, 0, -1):
        i = cut[d][j]
        chunks.append(ordered[i:j])
        j = i
    return chunks[::-1]


def _loop_miles(day_stops: list[dict]) -> float:
    """Straight-line miles for home -> stops (nearest-neighbor) -> home.
    A cheap estimate, only used to decide how many days to split into."""
    remaining = day_stops.copy()
    lat, lon, total = HOME_BASE_LAT, HOME_BASE_LON, 0.0
    while remaining:
        nxt = min(remaining, key=lambda s: haversine_miles(lat, lon, s["latitude"], s["longitude"]))
        remaining.remove(nxt)
        total += haversine_miles(lat, lon, nxt["latitude"], nxt["longitude"])
        lat, lon = nxt["latitude"], nxt["longitude"]
    return total + haversine_miles(lat, lon, HOME_BASE_LAT, HOME_BASE_LON)


def _plan_days(stops: list[dict], workdays: int, stops_per_day: int) -> list[list[dict]]:
    """Fewest days that keep each day to the rep's normal stop count *and*
    a drivable loop -- a handful of stops in opposite corners of the
    territory (Kissimmee and Sarasota) is still two days, not one."""
    if not stops:
        return []
    days = max(1, min(workdays, math.ceil(len(stops) / stops_per_day)))
    chunks = _split_into_days(stops, days, stops_per_day)
    while days < min(workdays, len(stops)) and max(_loop_miles(c) for c in chunks) > MAX_DAY_LOOP_MILES:
        days += 1
        chunks = _split_into_days(stops, days, stops_per_day)
    return _merge_short_days(chunks, stops_per_day)


def _merge_short_days(chunks: list[list[dict]], stops_per_day: int) -> list[list[dict]]:
    """Fold neighboring days (in sweep order) together while the combined
    day still fits -- e.g. a lone stop near home rides along with the
    next day instead of becoming its own trip."""
    cap = max(stops_per_day, max(len(c) for c in chunks))
    while len(chunks) > 1:
        best = None
        for i in range(len(chunks) - 1):
            merged = chunks[i] + chunks[i + 1]
            miles = _loop_miles(merged)
            if len(merged) <= cap and miles <= MAX_DAY_LOOP_MILES and (best is None or miles < best[0]):
                best = (miles, i)
        if best is None:
            break
        i = best[1]
        chunks = chunks[:i] + [chunks[i] + chunks[i + 1]] + chunks[i + 2 :]
    return chunks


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


# Which due stops make the cut when a rep can't fit them all: the
# sponsor's best accounts first, then new accounts (TBD -- graded after
# their first 60 days), then the monthly C accounts; most overdue first
# within each.
_PRIORITY = {"A": 0, "B": 1, "TBD": 2, None: 2, "C": 3, "D": 4}


def day_label(work_date: date) -> str:
    """'Mon Oct 5' -- how a route day is named everywhere it is shown."""
    return f"{WEEKDAY_NAMES[work_date.weekday()]} {work_date.strftime('%b')} {work_date.day}"


def _work_dates(
    as_of: date, planning_days: int, schedule: RepSchedule, days_off: frozenset[date] = frozenset()
) -> list[date]:
    """The rep's usual work days in the window, less the days a manager has
    marked them unavailable (S-3.10). Every day off can leave none: the rep
    then gets no stops, and their due accounts are listed as over capacity."""
    window = [as_of + timedelta(days=i) for i in range(planning_days)]
    dates = [d for d in window if d.weekday() in schedule.weekdays] or window[:1]
    return [d for d in dates if d not in days_off]


def _legs(stops: list[dict]) -> list[float]:
    """Each stop's leg miles, as already measured on the stop."""
    return [s["distance_from_previous_miles"] for s in stops]


def _straight_legs(stops: list[dict]) -> list[float]:
    """Straight-line leg miles from Keel Farms through `stops` -- cheap
    enough to try every insertion point when placing a restricted stop."""
    points = [(HOME_BASE_LAT, HOME_BASE_LON)] + [(s["latitude"], s["longitude"]) for s in stops]
    return [haversine_miles(*a, *b) for a, b in itertools.pairwise(points)]


def _fits(stops: list[dict], day: date) -> bool:
    legs = _straight_legs(stops)
    return not any(blocked_on(s, day) for s in stops) and not any(
        too_late(s, t) for s, t in zip(stops, arrivals(stops, legs), strict=True)
    )


def _remeasure(stops: list[dict], use_osrm: bool, client: httpx.Client | None) -> None:
    """Set each stop's leg miles for the order it is now in, measured the
    same way as the rest of the route."""
    lat, lon = HOME_BASE_LAT, HOME_BASE_LON
    for stop in stops:
        if use_osrm:
            (miles,) = get_travel_distances_miles_batch(lat, lon, [(stop["latitude"], stop["longitude"])], client=client)
        else:
            miles = haversine_miles(lat, lon, stop["latitude"], stop["longitude"])
        stop["distance_from_previous_miles"] = round(miles, 1)
        lat, lon = stop["latitude"], stop["longitude"]


def _mark_unscheduled(stop: dict, reason: UnscheduledReason, detail: str) -> None:
    """Record on a due stop why it is not scheduled this week (S-3.2)."""
    stop["unscheduled_reason"] = reason
    stop["unscheduled_detail"] = detail


def _respect_restrictions(
    days: list[tuple[date, list[dict]]],
    stops_per_day: int,
    use_osrm: bool,
    client: httpx.Client | None,
) -> list[dict]:
    """S-3.11: no stop on its account's blocked weekday or outside its
    receiving hours. Stops that break a rule are taken out of their day,
    then each is put back where it fits for the fewest extra miles -- any
    of the rep's days, any position, as long as that day still breaks no
    rule and stays within its normal stop count. The tightest windows are
    placed first. A stop that fits nowhere is returned, with the reason,
    to be listed instead of scheduled. `days` is changed in place."""
    if not any(s.get("blocked_weekdays") or receiving_window(s) for _, stops in days for s in stops):
        return []

    pending: list[dict] = []
    changed: set[int] = set()
    for i, (day, stops) in enumerate(days):
        for stop in [s for s in stops if blocked_on(s, day)]:
            stops.remove(stop)
            pending.append(stop)
            changed.add(i)
        # Remove the first stop that arrives too late until none does --
        # each removal makes the rest of the day earlier.
        while True:
            late = next(
                (s for s, t in zip(stops, arrivals(stops, _straight_legs(stops)), strict=True) if too_late(s, t)),
                None,
            )
            if late is None:
                break
            stops.remove(late)
            pending.append(late)
            changed.add(i)

    def tightness(stop: dict) -> int:
        window = receiving_window(stop)
        return window[1] - window[0] if window else 24 * 60

    unplaced = []
    for stop in sorted(pending, key=tightness):
        best: tuple[float, int, int] | None = None
        for i, (day, stops) in enumerate(days):
            if len(stops) >= stops_per_day or blocked_on(stop, day):
                continue
            base = sum(_straight_legs(stops))
            for position in range(len(stops) + 1):
                trial = [*stops[:position], stop, *stops[position:]]
                if _fits(trial, day):
                    extra = sum(_straight_legs(trial)) - base
                    if best is None or extra < best[0]:
                        best = (extra, i, position)
        if best is None:
            window = window_label(stop)
            why = f"receives only {window}" if window else "blocked on every day the rep works"
            stop["reason"] = f"Not scheduled: {why} and no day this week fits. {stop['reason']}"
            _mark_unscheduled(stop, UnscheduledReason.DELIVERY_RESTRICTIONS, f"It {why}, and no day this week fits.")
            unplaced.append(stop)
            continue
        _, i, position = best
        days[i][1].insert(position, stop)
        changed.add(i)

    for i in changed:
        _remeasure(days[i][1], use_osrm, client)
    # Placement used straight-line miles; roads are longer. Check every day
    # again on its measured legs, so the rule holds with road distances too.
    for _, stops in days:
        while True:
            late = next(
                (s for s, t in zip(stops, arrivals(stops, _legs(stops)), strict=True) if too_late(s, t)),
                None,
            )
            if late is None:
                break
            stops.remove(late)
            late["reason"] = f"Not scheduled: receives only {window_label(late)}, too early to reach by road. {late['reason']}"
            _mark_unscheduled(
                late,
                UnscheduledReason.DELIVERY_RESTRICTIONS,
                f"It receives only {window_label(late)}, too early to reach by road.",
            )
            unplaced.append(late)
            _remeasure(stops, use_osrm, client)
    return unplaced


def _build_rep_route(
    stops: list[dict],
    use_osrm: bool,
    client: httpx.Client | None,
    as_of: date,
    planning_days: int = 7,
    schedule: RepSchedule = DEFAULT_SCHEDULE,
    days_off: frozenset[date] = frozenset(),
) -> dict:
    """Fit a rep's due stops to their own work days (see rep_schedule.py),
    split them into geographic days (see _split_into_days), order each
    day from the home base, then (when OSRM is available) fetch the actual
    road-following path for the map -- see get_route_geometry's docstring
    for why that's a separate, best-effort call.

    Stops beyond what the rep's days can hold come back as `overflow`
    rather than being crammed into 20-stop days.
    """
    dates = _work_dates(as_of, planning_days, schedule, days_off)
    capacity = len(dates) * schedule.stops_per_day
    by_priority = sorted(stops, key=lambda s: (_PRIORITY.get(s["grade"], 3), s["due_date"]))
    scheduled, overflow = by_priority[:capacity], by_priority[capacity:]
    # S-3.7: what doesn't fit is listed as Over Capacity, lowest priority first out.
    full = (
        "The rep has no work days available this week."
        if capacity == 0
        else f"The rep's week is full ({capacity} stops); higher-priority accounts come first."
    )
    for stop in overflow:
        _mark_unscheduled(stop, UnscheduledReason.OVER_CAPACITY, full)

    days = [
        (dates[i], _nearest_neighbor_order(day_stops, use_osrm, client, number_stops=False))
        for i, day_stops in enumerate(_plan_days(scheduled, len(dates), schedule.stops_per_day))
    ]
    # The geographic split can leave an empty work date unused; a stop
    # moved off its blocked day can go there.
    used = {work_date for work_date, _ in days}
    days += [(d, []) for d in dates if d not in used]
    days.sort(key=lambda day: day[0])
    overflow += _respect_restrictions(days, schedule.stops_per_day, use_osrm, client)

    ordered: list[dict] = []
    waypoints = [(HOME_BASE_LAT, HOME_BASE_LON)]
    for day, (work_date, day_ordered) in enumerate((d for d in days if d[1]), start=1):
        for stop, arrival in zip(day_ordered, arrivals(day_ordered, _legs(day_ordered)), strict=True):
            stop["day"] = day
            stop["day_date"] = work_date.isoformat()
            stop["day_label"] = day_label(work_date)
            stop["arrival_time"] = clock_label(arrival)
        ordered.extend(day_ordered)
        waypoints += [(s["latitude"], s["longitude"]) for s in day_ordered] + [(HOME_BASE_LAT, HOME_BASE_LON)]
    for i, stop in enumerate(ordered, start=1):
        stop["stop_order"] = i

    route_geometry = None
    if use_osrm and ordered:
        geometry = get_route_geometry(waypoints, client=client)
        if geometry is not None:
            route_geometry = [[lat, lon] for lat, lon in geometry]

    for stop in ordered + overflow:
        stop["due_date"] = stop["due_date"].isoformat()
    return {
        "stops": ordered,
        "route_geometry": route_geometry,
        "overflow": overflow,
        "schedule": schedule.describe(),
        "capacity": capacity,
        "stops_per_day": schedule.stops_per_day,
        "weekdays": list(schedule.weekdays),
    }


def _due_stop(
    account: Account,
    recommendation_key: str | None,
    grade: AccountGrade,
    as_of: date,
    planned_visit: date | None,
) -> dict | None:
    """When `account` is next due and why, as a route-stop dict -- or None
    if it has no standing schedule at all.

    `planned_visit` is for planning a future week: a stop already planned
    in an earlier week's plan counts as a visit on that week's Monday, so
    a weekly account comes due again the following week and a 14-day one
    isn't planned twice. A real visit newer than the planned one wins.
    """
    # Call Only / Drop accounts (grade D) get no standing route stop --
    # the sponsor's own sheet keeps them off routes the same way. A
    # manager's pinned interval (Specification 3.2.2) overrides that --
    # see resolve_visit_interval_days's docstring.
    interval_days = resolve_visit_interval_days(account, grade)
    if interval_days is None and account.visits:
        return None
    last_visit_date = max((v.visit_date for v in account.visits), default=None)
    counts_planned_visit = planned_visit is not None and (last_visit_date is None or planned_visit > last_visit_date)
    if counts_planned_visit:
        last_visit_date = planned_visit
        if interval_days is None:
            # Never visited and on no schedule yet ("visit now"). Once it is
            # planned, that planned visit counts as its first visit, with no
            # order known yet, so it comes due again on the new-account
            # interval for no order (AGENTS D25) -- not every week, and never
            # with no interval at all.
            interval_days = GRADING_POLICY.new_interval_no_order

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
        "street_address": account.street_address,
        "zip_code": account.zip_code,
        "latitude": account.latitude,
        "longitude": account.longitude,
        "rep_name": account.rep.name,
        "rep_id": account.rep_id,
        "days_since_last_visit": days_since,
        "due_date": due_date,
        "recommendation": recommendation_key or "no_recent_data",
        "grade": grade.grade,
        "grade_action": grade.action,
        "reason": reason,
        "effective_interval_days": interval_days,
        "override_weekday": account.override_weekday,
        "override_weekday_enforced": False,
        # Delivery restrictions (S-3.11), honored by _respect_restrictions.
        **restrictions_of(account),
    }


def due_stops_by_account(
    db: Session,
    as_of: date,
    planned_visits: dict[int, date] | None = None,
    recommendations: list[dict] | None = None,
) -> dict[int, dict]:
    """Due information for every active account with a standing
    schedule, keyed by account id -- whether or not it falls inside any
    particular window. generate_routes() filters this to a window; a
    saved route plan (manager_control.py) also uses it to label its stops
    and flag accounts that have come due since the plan was made.

    Accounts that can't be routed are included too, with
    "unscheduled_reason"/"unscheduled_detail" set (see _unroutable): a due
    account is either a stop or listed with its reason (S-3.2).

    A caller that already has recommend_daily_assignments() for the same
    `as_of` can pass it as `recommendations` to avoid computing it twice.
    """
    planned_visits = planned_visits or {}
    # Recommendation categories are computed from the trailing 90-day
    # window; accounts with no visits in that window won't appear here,
    # but may still be "due" below based on their full visit history --
    # that's intentional, since a long-neglected account still needs a
    # routing decision even though there's no recent data to rank it on.
    if recommendations is None:
        recommendations = recommend_daily_assignments(db, as_of=as_of)
    recommendation_by_account = {r["account_id"]: r for r in recommendations}
    # Grades cover every account regardless of the 90-day recommendation
    # window, so a long-quiet account still gets a routing decision.
    grades = grade_all_accounts(db, as_of)
    # Visits and reps loaded up front: _due_stop reads both for every
    # account, and one lazy query each is what made the Routes page slow.
    # Inactive accounts (Manage Accounts tab) are never routed or listed.
    query = (
        select(Account)
        .where(Account.is_active)
        .options(selectinload(Account.visits), selectinload(Account.rep))
    )
    accounts = db.execute(query).scalars().all()

    result: dict[int, dict] = {}
    for account in accounts:
        rec = recommendation_by_account.get(account.id)
        stop = _due_stop(
            account, rec["recommendation"] if rec else None, grades[account.id], as_of, planned_visits.get(account.id)
        )
        if stop is not None:
            unroutable = _unroutable(account)
            if unroutable is not None:
                _mark_unscheduled(stop, *unroutable)
            result[account.id] = stop
    return result


def _unroutable(account: Account) -> tuple[UnscheduledReason, str] | None:
    """Why `account` can't be put on a route at all, if it can't -- checked
    in UnscheduledReason's order, so it gets the first that applies (an
    inactive rep is still mentioned when a location problem comes first)."""
    rep_note = (
        "" if account.rep.is_active else f" Its rep, {account.rep.name}, is also marked inactive."
    )
    if account.latitude is None or account.longitude is None:
        # Real imported data whose address couldn't be placed (see
        # import_mobisoft.py) -- no pin to route to.
        return (
            UnscheduledReason.NO_LOCATION,
            f"No map location -- its address couldn't be placed on the map.{rep_note}",
        )
    miles = haversine_miles(HOME_BASE_LAT, HOME_BASE_LON, account.latitude, account.longitude)
    if miles > SERVICE_RADIUS_MILES:
        # Outside the area reps drive (S-3.4), pinned interval or not: the
        # manager decides -- handle it by phone, add it by hand, or deactivate it.
        return (
            UnscheduledReason.OUTSIDE_SERVICE_AREA,
            f"{miles:.0f} mi from Keel Farms (limit {SERVICE_RADIUS_MILES:.0f}).{rep_note}",
        )
    if not account.rep.is_active:
        return (
            UnscheduledReason.REP_INACTIVE,
            f"Its rep, {account.rep.name}, is marked inactive -- assign the account to an active rep.",
        )
    return None


# How each reason is shown (S-3.2, S-3.7 name "No location" and "Over Capacity").
UNSCHEDULED_LABELS = {
    UnscheduledReason.NO_LOCATION: "No location",
    UnscheduledReason.OUTSIDE_SERVICE_AREA: "Outside service area",
    UnscheduledReason.REP_INACTIVE: "Rep inactive",
    UnscheduledReason.OVER_CAPACITY: "Over Capacity",
    UnscheduledReason.DELIVERY_RESTRICTIONS: "Delivery restrictions",
}
_REASON_ORDER = {reason: i for i, reason in enumerate(UnscheduledReason)}


def _unscheduled_entry(stop: dict, rep_name: str, rep_id: int) -> dict:
    due = stop["due_date"]
    return {
        "account_id": stop["account_id"],
        "account_name": stop["account_name"],
        "city": stop["city"],
        # For fixing a "No location" entry in place (S-1.8).
        "street_address": stop["street_address"],
        "zip_code": stop["zip_code"],
        "rep_id": rep_id,
        "rep_name": rep_name,
        "grade": stop["grade"],
        "due_date": due if isinstance(due, str) else due.isoformat(),
        "reason": stop["unscheduled_reason"].value,
        "reason_label": UNSCHEDULED_LABELS[stop["unscheduled_reason"]],
        "detail": stop["unscheduled_detail"],
    }


def plan_week(
    db: Session,
    as_of: date | None = None,
    planning_days: int = 7,
    planned_visits: dict[int, date] | None = None,
    recommendations: list[dict] | None = None,
) -> dict:
    """The routes for the window (see generate_routes) and every due account
    that isn't on one, with why (S-3.2): no location, outside the service
    area, an inactive rep, over capacity, or delivery restrictions. Each due
    account is a stop or one "unscheduled" entry, never both.
    """
    if planning_days <= 0:
        raise ValueError("planning_days must be positive")

    as_of = as_of or datetime.now(tz=timezone.utc).date()
    planning_end = as_of + timedelta(days=planning_days)

    # Checked once per request, not once per pairwise comparison -- see
    # is_osrm_available's docstring.
    use_osrm = is_osrm_available()
    schedules = rep_schedules(db)
    schedule_by_rep: dict[str, RepSchedule] = {}
    off = days_off_by_rep(db, as_of, as_of + timedelta(days=planning_days - 1))
    days_off_by_name: dict[str, frozenset[date]] = {}
    rep_id_by_name: dict[str, int] = {}

    routable: dict[str, list[dict]] = {}
    unscheduled: list[dict] = []
    for stop in due_stops_by_account(db, as_of, planned_visits, recommendations).values():
        if stop["due_date"] > planning_end:
            continue
        rep_name = stop.pop("rep_name")
        rep_id = stop.pop("rep_id")
        if "unscheduled_reason" in stop:
            unscheduled.append(_unscheduled_entry(stop, rep_name, rep_id))
            continue
        schedule_by_rep[rep_name] = schedules.get(rep_id, DEFAULT_SCHEDULE)
        days_off_by_name[rep_name] = frozenset(off.get(rep_id, ()))
        rep_id_by_name[rep_name] = rep_id
        routable.setdefault(rep_name, []).append(stop)

    def build(client: httpx.Client | None) -> dict[str, dict]:
        return {
            rep_name: _build_rep_route(
                stops, use_osrm, client, as_of, planning_days, schedule_by_rep[rep_name], days_off_by_name[rep_name]
            )
            for rep_name, stops in routable.items()
        }

    if use_osrm:
        # One shared connection across every rep's nearest-neighbor
        # construction (and route-geometry fetch) in this request, not one
        # per OSRM call -- see get_travel_distances_miles_batch's docstring.
        with httpx.Client(timeout=OSRM_TIMEOUT_SECONDS) as client:
            routes = build(client)
    else:
        routes = build(None)

    for rep_name, route in routes.items():
        unscheduled += [_unscheduled_entry(stop, rep_name, rep_id_by_name[rep_name]) for stop in route["overflow"]]
    unscheduled.sort(
        key=lambda u: (
            _REASON_ORDER[UnscheduledReason(u["reason"])],
            u["rep_name"],
            _PRIORITY.get(u["grade"], 3),
            u["due_date"],
            u["account_name"],
        )
    )
    return {"routes": routes, "unscheduled": unscheduled}


def generate_routes(
    db: Session,
    as_of: date | None = None,
    planning_days: int = 7,
    planned_visits: dict[int, date] | None = None,
    recommendations: list[dict] | None = None,
) -> dict[str, dict]:
    """Accounts whose next scheduled visit falls within the upcoming
    planning window (default 7 days), matching the sponsor's "generate
    routes for the next 1-2 weeks" workflow -- not just accounts that are
    already overdue as of today. Routes only, by rep name; plan_week also
    lists the due accounts that aren't on a route.

    `planned_visits` (account id -> date) counts stops already planned in
    earlier weeks as visits -- see _due_stop.
    """
    return plan_week(db, as_of, planning_days, planned_visits, recommendations)["routes"]
