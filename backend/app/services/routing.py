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
from datetime import date, datetime, time, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.models import Account, UnscheduledReason
from app.services.arrival import (
    arrivals,
    back_at,
    blocked_on,
    clock_label,
    minutes_of,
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
from app.services.rep_schedule import WEEKDAY_NAMES
from app.services.rep_week import RepWeek, WorkDay, build_week, rep_weeks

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


def _legs(stops: list[dict]) -> list[float]:
    """Each stop's leg miles, as already measured on the stop."""
    return [s["distance_from_previous_miles"] for s in stops]


def _straight_legs(stops: list[dict]) -> list[float]:
    """Straight-line leg miles from Keel Farms through `stops` -- cheap
    enough to try every insertion point when placing a restricted stop."""
    points = [(HOME_BASE_LAT, HOME_BASE_LON)] + [(s["latitude"], s["longitude"]) for s in stops]
    return [haversine_miles(*a, *b) for a, b in itertools.pairwise(points)]


def _back_miles(stops: list[dict]) -> float:
    """Straight-line miles from the day's last stop back to Keel Farms."""
    if not stops:
        return 0.0
    return haversine_miles(stops[-1]["latitude"], stops[-1]["longitude"], HOME_BASE_LAT, HOME_BASE_LON)


def _road_back_miles(
    stops: list[dict], use_osrm: bool, client: httpx.Client | None, cache: dict | None = None
) -> float:
    """Miles from the day's last stop back to Keel Farms, by road when OSRM
    is available -- measured the same way as the day's other legs. `cache`
    (last stop's coordinates -> miles) saves asking OSRM twice."""
    if not stops or not use_osrm:
        return _back_miles(stops)
    point = (stops[-1]["latitude"], stops[-1]["longitude"])
    if cache is not None and point in cache:
        return cache[point]
    (miles,) = get_travel_distances_miles_batch(*point, [(HOME_BASE_LAT, HOME_BASE_LON)], client=client)
    if cache is not None:
        cache[point] = miles
    return miles


def _late_stop(stops: list[dict], legs: list[float], start: time) -> dict | None:
    """The first stop reached after its store stops receiving, if any."""
    return next((s for s, t in zip(stops, arrivals(stops, legs, start), strict=True) if too_late(s, t)), None)


def _past_end(stops: list[dict], legs: list[float], work_day: WorkDay, back_miles: float | None = None) -> bool:
    """True when the day gets back to Keel Farms after the rep's end time
    (S-3.5). The drive home is straight-line unless `back_miles` is given."""
    back = _back_miles(stops) if back_miles is None else back_miles
    return back_at(stops, legs, back, work_day.start) > minutes_of(work_day.end)


def _straight_loop(stops: list[dict]) -> float:
    """Straight-line miles from Keel Farms through `stops`, in this order, and back."""
    return sum(_straight_legs(stops)) + _back_miles(stops)


def _fits(stops: list[dict], work_day: WorkDay) -> bool:
    """`stops`, in this order, break no store's restrictions (S-3.11), are
    done in the rep's hours that day (S-3.5), and keep the day's loop within
    MAX_DAY_LOOP_MILES (S-3.6)."""
    legs = _straight_legs(stops)
    return (
        not any(blocked_on(s, work_day.day) for s in stops)
        and _late_stop(stops, legs, work_day.start) is None
        and not _past_end(stops, legs, work_day)
        and sum(legs) + _back_miles(stops) <= MAX_DAY_LOOP_MILES
    )


def _priority_key(stop: dict) -> tuple:
    """Higher = less important: the first stop to give up when a rep's day
    or week is full."""
    return (_PRIORITY.get(stop["grade"], 3), stop["due_date"])


def _farthest_of_the_least_important(stops: list[dict]) -> dict:
    """The stop to take out of a day that is too long (S-3.6): of the stops
    in the day's lowest grade group, the one whose removal saves the most
    miles -- usually the far outlier -- so higher grades stay put (S-3.7)."""
    lowest = max(_PRIORITY.get(s["grade"], 3) for s in stops)
    loop = _straight_loop(stops)

    def saved(stop: dict) -> float:
        return loop - _straight_loop([s for s in stops if s is not stop])

    return max((s for s in stops if _PRIORITY.get(s["grade"], 3) == lowest), key=lambda s: (saved(s), s["due_date"]))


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


NOT_ENOUGH_HOURS = "Not enough hours in the rep's week: no day this week can fit it before their end time."
TOO_FAR_FOR_A_DAY = (
    f"No day this week can fit it within the {MAX_DAY_LOOP_MILES:.0f}-mile daily limit, "
    "with the rep's other stops that day."
)
BUMPED = "A higher-priority account took its place: the rep's week has no other room for it."
NO_WORK_DAYS = "The rep has no work days available this week."


def _best_place(stop: dict, days: list[tuple[WorkDay, list[dict]]], stops_per_day: int) -> tuple[float, int, int] | None:
    """(extra miles, day index, position) of the cheapest place `stop` fits."""
    best: tuple[float, int, int] | None = None
    for i, (work_day, stops) in enumerate(days):
        if len(stops) >= stops_per_day or blocked_on(stop, work_day.day):
            continue
        base = sum(_straight_legs(stops))
        for position in range(len(stops) + 1):
            trial = [*stops[:position], stop, *stops[position:]]
            if _fits(trial, work_day):
                extra = sum(_straight_legs(trial)) - base
                if best is None or extra < best[0]:
                    best = (extra, i, position)
    return best


def _best_swap(stop: dict, days: list[tuple[WorkDay, list[dict]]]) -> tuple[float, int, dict, int] | None:
    """Where `stop` can take the place of a lower-priority stop (S-3.7):
    (extra miles, day index, the stop it replaces, position) -- the cheapest."""
    best: tuple[float, int, dict, int] | None = None
    for i, (work_day, stops) in enumerate(days):
        if blocked_on(stop, work_day.day):
            continue
        for other in stops:
            if _priority_key(other) <= _priority_key(stop):
                continue
            rest = [s for s in stops if s is not other]
            base = sum(_straight_legs(stops))
            for position in range(len(rest) + 1):
                trial = [*rest[:position], stop, *rest[position:]]
                if _fits(trial, work_day):
                    extra = sum(_straight_legs(trial)) - base
                    if best is None or extra < best[0]:
                        best = (extra, i, other, position)
    return best


def _fit_days(
    days: list[tuple[WorkDay, list[dict]]],
    stops_per_day: int,
    use_osrm: bool,
    client: httpx.Client | None,
    back_cache: dict | None = None,
) -> list[dict]:
    """No stop on its account's blocked weekday or outside its receiving
    hours (S-3.11), every day back at Keel Farms by the rep's end time
    (S-3.5), and no day's loop over MAX_DAY_LOOP_MILES (S-3.6).

    Stops that break a rule are taken out of their day -- from a day that
    is too long, the farthest of its least important stops; from one that
    runs late, its lowest-priority stops -- then each is put back where it
    fits for the fewest extra miles: any of the rep's days, any position, as
    long as that day still breaks no rule and stays within its stop count.
    The tightest receiving windows are placed first, then the most important
    stops. One that fits nowhere takes the place of a lower-priority stop if
    it fits there instead (that stop is then placed elsewhere or listed), so
    nothing listed outranks a scheduled stop where swapping can help (S-3.7).
    A stop that fits nowhere is returned, with the reason, to be listed
    instead of scheduled. `days` is changed in place."""
    pending: list[dict] = []
    why: dict[int, str] = {}  # id() of a removed stop -> "hours" or "distance"
    changed: set[int] = set()
    for i, (work_day, stops) in enumerate(days):
        for stop in [s for s in stops if blocked_on(s, work_day.day)]:
            stops.remove(stop)
            pending.append(stop)
            changed.add(i)
        # Remove the first stop that arrives too late until none does --
        # each removal makes the rest of the day earlier.
        while (late := _late_stop(stops, _straight_legs(stops), work_day.start)) is not None:
            stops.remove(late)
            pending.append(late)
            changed.add(i)
        while stops and _straight_loop(stops) > MAX_DAY_LOOP_MILES:
            far = _farthest_of_the_least_important(stops)
            stops.remove(far)
            pending.append(far)
            why[id(far)] = "distance"
            changed.add(i)
        while stops and _past_end(stops, _straight_legs(stops), work_day):
            least = max(stops, key=_priority_key)
            stops.remove(least)
            pending.append(least)
            why[id(least)] = "hours"
            changed.add(i)

    def tightness(stop: dict) -> int:
        window = receiving_window(stop)
        return window[1] - window[0] if window else 24 * 60

    def list_it(stop: dict) -> None:
        if why.get(id(stop)) == "hours":
            stop["reason"] = f"Not scheduled: not enough hours in the rep's week. {stop['reason']}"
            _mark_unscheduled(stop, UnscheduledReason.OVER_CAPACITY, NOT_ENOUGH_HOURS)
        elif why.get(id(stop)) == "distance":
            stop["reason"] = f"Not scheduled: too far to fit in a day this week. {stop['reason']}"
            _mark_unscheduled(stop, UnscheduledReason.OVER_CAPACITY, TOO_FAR_FOR_A_DAY)
        elif why.get(id(stop)) == "bumped":
            stop["reason"] = f"Not scheduled: a higher-priority account took its place. {stop['reason']}"
            _mark_unscheduled(stop, UnscheduledReason.OVER_CAPACITY, BUMPED)
        else:
            window = window_label(stop)
            reason = f"receives only {window}" if window else "blocked on every day the rep works"
            stop["reason"] = f"Not scheduled: {reason} and no day this week fits. {stop['reason']}"
            _mark_unscheduled(stop, UnscheduledReason.DELIVERY_RESTRICTIONS, f"It {reason}, and no day this week fits.")
        unplaced.append(stop)

    unplaced: list[dict] = []
    for stop in sorted(pending, key=lambda s: (tightness(s), _priority_key(s))):
        place = _best_place(stop, days, stops_per_day)
        if place is not None:
            _, i, position = place
            days[i][1].insert(position, stop)
            changed.add(i)
            continue
        swap = _best_swap(stop, days)
        if swap is None:
            list_it(stop)
            continue
        _, i, bumped, position = swap
        days[i][1].remove(bumped)
        days[i][1].insert(position, stop)
        changed.add(i)
        # The stop it replaced gets one try at any other room; no chain of swaps.
        place = _best_place(bumped, days, stops_per_day)
        if place is None:
            why[id(bumped)] = "bumped"
            list_it(bumped)
        else:
            _, j, position = place
            days[j][1].insert(position, bumped)
            changed.add(j)

    for i in changed:
        _remeasure(days[i][1], use_osrm, client)
    # Placement used straight-line miles; roads are longer. Check every day
    # again on its measured legs, so the rules hold with road distances too.
    for work_day, stops in days:
        while (late := _late_stop(stops, _legs(stops), work_day.start)) is not None:
            stops.remove(late)
            late["reason"] = f"Not scheduled: receives only {window_label(late)}, too early to reach by road. {late['reason']}"
            _mark_unscheduled(
                late,
                UnscheduledReason.DELIVERY_RESTRICTIONS,
                f"It receives only {window_label(late)}, too early to reach by road.",
            )
            unplaced.append(late)
            _remeasure(stops, use_osrm, client)
        while stops and (loop := sum(_legs(stops)) + _road_back_miles(stops, use_osrm, client, back_cache)) > MAX_DAY_LOOP_MILES:
            far = _farthest_of_the_least_important(stops)
            stops.remove(far)
            far["reason"] = f"Not scheduled: too far to fit in a day this week. {far['reason']}"
            _mark_unscheduled(
                far,
                UnscheduledReason.OVER_CAPACITY,
                f"By road, {day_label(work_day.day)} would be {loop:.0f} miles, over the "
                f"{MAX_DAY_LOOP_MILES:.0f}-mile daily limit.",
            )
            unplaced.append(far)
            _remeasure(stops, use_osrm, client)
        while stops and _past_end(stops, _legs(stops), work_day, _road_back_miles(stops, use_osrm, client, back_cache)):
            least = max(stops, key=_priority_key)
            stops.remove(least)
            least["reason"] = f"Not scheduled: not enough hours in the rep's week. {least['reason']}"
            _mark_unscheduled(
                least,
                UnscheduledReason.OVER_CAPACITY,
                f"Not enough hours in the rep's week: by road, {day_label(work_day.day)} would end after "
                f"{clock_label(minutes_of(work_day.end))}.",
            )
            unplaced.append(least)
            _remeasure(stops, use_osrm, client)
    return unplaced


def _build_rep_route(
    stops: list[dict],
    use_osrm: bool,
    client: httpx.Client | None,
    week: RepWeek,
) -> dict:
    """Fit a rep's due stops to their work days this week (rep_week.py: set
    by a manager, or estimated from check-ins, less days off -- every day
    off can leave none, and their due accounts are then Over Capacity),
    split them into geographic days (see _split_into_days), order each
    day from the home base, keep each day within the stores' restrictions
    and the rep's hours (_fit_days), then (when OSRM is available) fetch the
    actual road-following path for the map -- see get_route_geometry's
    docstring for why that's a separate, best-effort call.

    Stops beyond what the rep's days can hold come back as `overflow`
    rather than being crammed into 20-stop days.
    """
    work_days = list(week.work_days)
    capacity = week.capacity
    by_priority = sorted(stops, key=_priority_key)
    scheduled, overflow = by_priority[:capacity], by_priority[capacity:]
    # S-3.7: what doesn't fit is listed as Over Capacity, lowest priority first out.
    full = (
        NO_WORK_DAYS
        if capacity == 0
        else f"The rep's week is full ({capacity} stops); higher-priority accounts come first."
    )
    for stop in overflow:
        _mark_unscheduled(stop, UnscheduledReason.OVER_CAPACITY, full)

    days = [
        (work_days[i], _nearest_neighbor_order(day_stops, use_osrm, client, number_stops=False))
        for i, day_stops in enumerate(_plan_days(scheduled, len(work_days), week.stops_per_day))
    ]
    # The geographic split can leave an empty work date unused; a stop
    # moved off its blocked day, or off a day that ran late, can go there.
    used = {work_day.day for work_day, _ in days}
    days += [(w, []) for w in work_days if w.day not in used]
    days.sort(key=lambda day: day[0].day)
    back_cache: dict = {}
    overflow += _fit_days(days, week.stops_per_day, use_osrm, client, back_cache)

    ordered: list[dict] = []
    day_hours: dict[str, dict] = {}
    waypoints = [(HOME_BASE_LAT, HOME_BASE_LON)]
    for day, (work_day, day_ordered) in enumerate((d for d in days if d[1]), start=1):
        legs = _legs(day_ordered)
        for stop, arrival in zip(day_ordered, arrivals(day_ordered, legs, work_day.start), strict=True):
            stop["day"] = day
            stop["day_date"] = work_day.day.isoformat()
            stop["day_label"] = day_label(work_day.day)
            stop["arrival_time"] = clock_label(arrival)
        back_miles = _road_back_miles(day_ordered, use_osrm, client, back_cache)
        day_hours[work_day.day.isoformat()] = day_hours_summary(
            work_day.start,
            work_day.end,
            back_at(day_ordered, legs, back_miles, work_day.start),
            sum(legs) + back_miles,
        )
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
        "schedule": week.describe(),
        # True when any of it is estimated from check-ins, not set by a manager.
        "estimated": week.days_estimated or week.stops_estimated,
        "capacity": capacity,
        "stops_per_day": week.stops_per_day,
        "weekdays": list(week.weekdays),
        # Each day's hours and when the rep is back, by date.
        "day_hours": day_hours,
    }


def day_hours_summary(start: time, end: time, back: int, loop_miles: float) -> dict:
    """A day's hours, when the rep gets back to Keel Farms and the whole
    loop's miles, as the Routes page shows them. `runs_past_end` and
    `over_day_limit` are only ever set after a manager's edit."""
    return {
        "start": clock_label(minutes_of(start)),
        "end": clock_label(minutes_of(end)),
        "back_at": clock_label(back),
        "runs_past_end": back > minutes_of(end),
        # Keel Farms and back (S-3.6).
        "loop_miles": round(loop_miles, 1),
        "day_limit_miles": MAX_DAY_LOOP_MILES,
        "over_day_limit": loop_miles > MAX_DAY_LOOP_MILES,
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
        # Delivery restrictions (S-3.11), honored by _fit_days.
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


def unscheduled_label(reason: UnscheduledReason, detail: str) -> str:
    # The stored bucket drives plan actions. The persisted detail also lets
    # existing plans retain their specific explanation without a migration.
    if reason == UnscheduledReason.OVER_CAPACITY:
        if detail == NO_WORK_DAYS:
            return "No work days"
        if detail == TOO_FAR_FOR_A_DAY or (detail.startswith("By road, ") and detail.endswith("-mile daily limit.")):
            return "Daily distance limit"
        if detail.startswith("Not enough hours in the rep's week:"):
            return "Working hours"
        if detail == BUMPED:
            return "Displaced by priority"
    return UNSCHEDULED_LABELS[reason]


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
        "reason_label": unscheduled_label(stop["unscheduled_reason"], stop["unscheduled_detail"]),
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
    weeks = rep_weeks(db, as_of, planning_days)
    window = [as_of + timedelta(days=i) for i in range(planning_days)]
    week_by_rep: dict[str, RepWeek] = {}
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
        week_by_rep[rep_name] = weeks.get(rep_id) or build_week(window)
        rep_id_by_name[rep_name] = rep_id
        routable.setdefault(rep_name, []).append(stop)

    def build(client: httpx.Client | None) -> dict[str, dict]:
        return {
            rep_name: _build_rep_route(stops, use_osrm, client, week_by_rep[rep_name])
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
    # S-N3.1: whether the miles and stop order used roads or, with road
    # routing unavailable, straight lines.
    return {"routes": routes, "unscheduled": unscheduled, "road_distances": use_osrm}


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
