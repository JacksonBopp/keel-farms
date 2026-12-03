"""Feature 5, Manager Control: turning a generate_routes() snapshot into
a persisted, editable RoutePlan a manager can adjust stop-by-stop, then
re-optimize (preserving locked stops) and approve.

Plans are weekly: one per calendar week (Monday-Sunday). Opening a week
returns its plan, creating it from the suggested route the first time
(open_week), so a manager never has to create one or remember to save.
Past weeks are read-only history; up to WEEKS_AHEAD_LIMIT future weeks can
be planned ahead.

generate_routes() (routing.py) stays fully stateless -- it's still what
each plan is seeded from, and still what the read-only Routes tab shows.
This module is the only place a route ever gets written to the database.
"""

from bisect import bisect_left
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from itertools import groupby

import httpx
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.models import (
    Account,
    ActivityType,
    PlanStatus,
    Rep,
    RoutePlan,
    RoutePlanStop,
    RoutePlanUnscheduled,
    UnscheduledReason,
)
from app.services.arrival import (
    arrivals,
    back_at,
    broken_restriction,
    clock_label,
    restrictions_of,
    window_label,
)
from app.services.cover import cover_suggestions
from app.services.distance import (
    OSRM_TIMEOUT_SECONDS,
    get_route_with_legs,
    haversine_miles,
    is_osrm_available,
)
from app.services.plan_review import skipped_accounts
from app.services.recommendation import recommend_daily_assignments
from app.services.rep_week import DAY_START, DEFAULT_DAY_END, rep_weeks
from app.services.routing import (
    SERVICE_RADIUS_MILES,
    _nearest_neighbor_order,
    _road_back_miles,
    day_hours_summary,
    day_label,
    due_stops_by_account,
    plan_week,
    unscheduled_label,
)

DAYS_IN_WEEK = 7
STRAIGHT_LINE = "straight_line"
# How far ahead a manager can plan -- further out, a plan leans more and
# more on earlier planned stops actually happening as planned.
WEEKS_AHEAD_LIMIT = 2


class PlanNotFoundError(Exception):
    """Raised when a route plan id doesn't exist, or a past week never had one."""


class StopNotFoundError(Exception):
    """Raised when a stop id doesn't exist within the given plan."""


class PlanLockedError(Exception):
    """Raised when attempting to change a plan that can't be edited."""


class PlanApprovedError(PlanLockedError):
    """Raised when attempting to mutate a plan that's already approved."""


class PastWeekError(PlanLockedError):
    """Raised when attempting to change a plan for a week that's already over."""


class StopLockedError(PlanLockedError):
    """Raised when attempting to move or remove a locked stop by hand."""


class WeekOutOfRangeError(ValueError):
    """Raised when opening a week further ahead than WEEKS_AHEAD_LIMIT."""


def _today() -> date:
    # A function rather than inline so tests can pin "today".
    return datetime.now(tz=timezone.utc).date()


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def week_start_for(day: date) -> date:
    """The Monday of the week containing `day`."""
    return day - timedelta(days=day.weekday())


def _get_plan_or_raise(db: Session, plan_id: int) -> RoutePlan:
    plan = db.get(RoutePlan, plan_id)
    if plan is None:
        raise PlanNotFoundError(f"Route plan {plan_id} not found")
    return plan


def _get_stop_or_raise(plan: RoutePlan, stop_id: int) -> RoutePlanStop:
    stop = next((s for s in plan.stops if s.id == stop_id), None)
    if stop is None:
        raise StopNotFoundError(f"Stop {stop_id} not found in plan {plan.id}")
    return stop


def _get_active_stop_or_raise(plan: RoutePlan, stop_id: int) -> RoutePlanStop:
    stop = _get_stop_or_raise(plan, stop_id)
    if stop.removed:
        raise StopNotFoundError(f"Stop {stop_id} was removed from plan {plan.id}")
    return stop


def _require_not_past(plan: RoutePlan) -> None:
    if plan.week_start < week_start_for(_today()):
        raise PastWeekError("This week is over -- its plan is read-only.")


def _require_draft(plan: RoutePlan) -> None:
    _require_not_past(plan)
    if plan.status == PlanStatus.APPROVED:
        raise PlanApprovedError("Plan is approved and can no longer be edited.")


def _require_unlocked(stop: RoutePlanStop, action: str) -> None:
    # A locked stop stays put until a manager unlocks it -- by hand as well
    # as through re-optimize (Specification 5.2.2). Called before anything
    # is changed, so a refused edit leaves the stop exactly as it was.
    if stop.locked:
        raise StopLockedError(f"{stop.account.name} is locked -- unlock it before you {action} it.")


def _day_sort_key(stop: RoutePlanStop) -> date:
    # Stops saved before days were stored have no day; they sort last.
    return stop.day_date or date.max


def _week_order(stop: RoutePlanStop) -> tuple[date, int]:
    return (_day_sort_key(stop), stop.stop_order)


def _active_rep_stops(plan: RoutePlan, rep_id: int) -> list[RoutePlanStop]:
    return sorted((s for s in plan.stops if s.rep_id == rep_id and not s.removed), key=_week_order)


def _renumber(rep_stops: list[RoutePlanStop]) -> None:
    """Numbers a rep's stops 1..n across the week with the days in date
    order. The order passed in is kept within each day (the sort is
    stable), so stop_order always reads day by day.
    """
    for i, stop in enumerate(sorted(rep_stops, key=_day_sort_key), start=1):
        stop.stop_order = i


def _require_day_in_week(plan: RoutePlan, day_date: date) -> None:
    if not plan.week_start <= day_date < plan.week_start + timedelta(days=DAYS_IN_WEEK):
        raise ValueError(f"{day_date:%b %d} is outside this plan's week")


def _lightest_day(db: Session, plan: RoutePlan, rep_id: int, rep_stops: list[RoutePlanStop]) -> date:
    """Where a stop goes when the manager doesn't pick a day: the rep's
    work day with the fewest stops, skipping days already gone by.
    """
    week = [plan.week_start + timedelta(days=i) for i in range(DAYS_IN_WEEK)]
    rep_week = rep_weeks(db, plan.week_start, DAYS_IN_WEEK).get(rep_id)
    work_days = (rep_week.dates if rep_week else []) or week[:1]
    candidates = [d for d in work_days if d >= _today()] or work_days
    load = Counter(s.day_date for s in rep_stops)
    return min(candidates, key=lambda d: (load[d], d))


def _save(db: Session, plan: RoutePlan) -> RoutePlan:
    plan.updated_at = _now()
    db.commit()
    db.refresh(plan)
    return plan


def planned_visits_before(db: Session, week_start: date) -> dict[int, date]:
    """Stops planned for the current week up to (not including)
    `week_start`, as account id -> that week's Monday -- the "count earlier
    planned stops as visits" input to generate_routes(). Past weeks aren't
    included: their real visits (or lack of them) already speak for
    themselves.
    """
    plans = db.execute(
        select(RoutePlan).where(
            RoutePlan.week_start >= week_start_for(_today()), RoutePlan.week_start < week_start
        )
    ).scalars()
    planned: dict[int, date] = {}
    for plan in plans:
        for stop in plan.stops:
            if not stop.removed:
                planned[stop.account_id] = max(planned.get(stop.account_id, plan.week_start), plan.week_start)
    return planned


def _populate_from_suggestion(db: Session, plan: RoutePlan) -> None:
    # Due on or before the week's Sunday, counted from its Monday.
    week = plan_week(
        db,
        as_of=plan.as_of,
        planning_days=DAYS_IN_WEEK - 1,
        planned_visits=planned_visits_before(db, plan.week_start),
    )
    routes = week["routes"]

    reps_by_name = {rep.name: rep for rep in db.query(Rep).all()}
    rows = [
        {
            "plan_id": plan.id,
            "rep_id": reps_by_name[rep_name].id,
            "account_id": stop["account_id"],
            "stop_order": stop["stop_order"],
            "original_stop_order": stop["stop_order"],
            "day_date": date.fromisoformat(stop["day_date"]),
            "original_day_date": date.fromisoformat(stop["day_date"]),
            "locked": False,
            "manually_added": False,
            "removed": False,
        }
        for rep_name, route in routes.items()
        for stop in route["stops"]
    ]
    # One batched insert rather than a round trip per stop; both callers
    # commit right after, which reloads plan.stops.
    if rows:
        db.execute(insert(RoutePlanStop), rows)

    # Every due account the suggestion left out, and why, as it stood when
    # the plan was made (S-3.2, S-3.7).
    unscheduled_rows = [
        {
            "plan_id": plan.id,
            "account_id": u["account_id"],
            "rep_id": u["rep_id"],
            "reason": UnscheduledReason(u["reason"]),
            "detail": u["detail"],
            "grade": u["grade"],
            "due_date": date.fromisoformat(u["due_date"]),
        }
        for u in week["unscheduled"]
    ]
    if unscheduled_rows:
        db.execute(insert(RoutePlanUnscheduled), unscheduled_rows)
    plan.unscheduled_recorded = True
    plan.built_with_road_distances = week["road_distances"]


def _day_summary(
    day_number: int,
    day_date: date | None,
    stops: int,
    miles: float,
    est_revenue: float,
    usual_max_stops: int,
    is_work_day: bool,
    route_geometry: list[list[float]] | None,
    rep_day_off: bool = False,
    hours: dict | None = None,
) -> dict:
    """One rep's day, as the Routes page shows it above that day's stops.
    `usual_max_stops` and `is_work_day` come from the rep's week (rep_week.py:
    set by a manager, or estimated from check-ins) so a manager can see at a
    glance when an edit has overloaded a day or used a day the rep isn't
    working.
    """
    return {
        "day": day_number,
        "day_date": day_date.isoformat() if day_date else None,
        "day_label": day_label(day_date) if day_date else None,
        "stops": stops,
        "miles": round(miles, 1),
        "est_revenue": round(est_revenue, 2),
        "usual_max_stops": usual_max_stops,
        "is_usual_work_day": is_work_day,
        # Marked unavailable after the plan was made (S-3.10): its stops
        # need moving, or the week resetting to a fresh suggestion.
        "rep_day_off": rep_day_off,
        # The rep's hours that day, when they're back at Keel Farms, and
        # whether that is after their end time (S-3.5) -- only an edit can
        # make it so (routing.day_hours_summary).
        **(
            hours
            or {
                "start": None,
                "end": None,
                "back_at": None,
                "runs_past_end": False,
                "loop_miles": None,
                "day_limit_miles": None,
                "over_day_limit": False,
            }
        ),
        "route_geometry": route_geometry,
    }


def open_week(db: Session, day: date | None = None) -> RoutePlan:
    """The plan for the week containing `day` (default: this week),
    created from the suggested route the first time that week is opened.
    """
    current_week = week_start_for(_today())
    week_start = week_start_for(day or _today())

    existing = db.execute(select(RoutePlan).where(RoutePlan.week_start == week_start)).scalar_one_or_none()
    if existing is not None:
        return existing

    if week_start < current_week:
        raise PlanNotFoundError(f"No plan was made for the week of {week_start.isoformat()}")
    if week_start > current_week + timedelta(weeks=WEEKS_AHEAD_LIMIT):
        raise WeekOutOfRangeError(f"Plans can only be made up to {WEEKS_AHEAD_LIMIT} weeks ahead")

    now = _now()
    plan = RoutePlan(
        week_start=week_start,
        as_of=week_start,
        status=PlanStatus.DRAFT,
        created_at=now,
        updated_at=now,
    )
    db.add(plan)
    try:
        db.flush()
    except IntegrityError:
        # Another request opened this same week a moment ago (week_start
        # is unique) -- use the plan it made instead of failing.
        db.rollback()
        return db.execute(select(RoutePlan).where(RoutePlan.week_start == week_start)).scalar_one()
    _populate_from_suggestion(db, plan)

    db.commit()
    db.refresh(plan)
    return plan


def _over_capacity_last_week(db: Session, week_start: date) -> set[int]:
    """Accounts the previous week's plan listed as Over Capacity -- shown so
    an account isn't left out two weeks running without the manager seeing."""
    previous = db.execute(
        select(RoutePlan).where(RoutePlan.week_start == week_start - timedelta(days=DAYS_IN_WEEK))
    ).scalar_one_or_none()
    if previous is None:
        return set()
    return {u.account_id for u in previous.unscheduled if u.reason == UnscheduledReason.OVER_CAPACITY}


def suggest_week(db: Session, day: date | None = None) -> dict:
    """The live suggested route for the week containing `day` (default:
    this week) -- recalculated from the latest visits, never saved. Same
    shape as serialize_plan's routes/route_geometry/totals so the Routes
    page can show it the same way, minus anything only a saved plan has
    (stop ids, locks, edits, flags).
    """
    current_week = week_start_for(_today())
    week_start = week_start_for(day or _today())
    if not current_week <= week_start <= current_week + timedelta(weeks=WEEKS_AHEAD_LIMIT):
        raise WeekOutOfRangeError(
            f"Suggestions are only available for this week and up to {WEEKS_AHEAD_LIMIT} weeks ahead"
        )

    recommendations = recommend_daily_assignments(db, as_of=week_start)
    week = plan_week(
        db,
        as_of=week_start,
        planning_days=DAYS_IN_WEEK - 1,
        planned_visits=planned_visits_before(db, week_start),
        recommendations=recommendations,
    )
    suggested = week["routes"]
    over_last_week = _over_capacity_last_week(db, week_start)
    avg_sale_by_account = {r["account_id"]: r["avg_sale_per_stop"] for r in recommendations}

    routes: dict[str, list[dict]] = {}
    route_geometry: dict[str, list[list[float]] | None] = {}
    totals_by_rep: dict[str, dict] = {}
    days_by_rep: dict[str, list[dict]] = {}
    for rep_name in sorted(suggested):
        rep_stops = suggested[rep_name]["stops"]
        rep_routes: list[dict] = []
        rep_days: list[dict] = []
        for day_number, day_group in groupby(rep_stops, key=lambda s: s["day"]):
            day_stops = list(day_group)
            for position, s in enumerate(day_stops, start=1):
                rep_routes.append(
                    {
                        "account_id": s["account_id"],
                        "account_name": s["account_name"],
                        "city": s["city"],
                        # For the CSV export, as on a saved plan's stops.
                        "street_address": s.get("street_address"),
                        "zip_code": s.get("zip_code"),
                        "latitude": s["latitude"],
                        "longitude": s["longitude"],
                        "stop_order": s["stop_order"],
                        "day": day_number,
                        "day_date": s["day_date"],
                        "day_label": s["day_label"],
                        "day_stop_order": position,
                        "distance_from_previous_miles": s["distance_from_previous_miles"],
                        "due_date": s["due_date"],
                        "reason": s["reason"],
                        "avg_sale_per_stop": avg_sale_by_account.get(s["account_id"]),
                        "arrival_time": s.get("arrival_time"),
                        "receiving_hours": window_label(s),
                    }
                )
            rep_days.append(
                _day_summary(
                    day_number,
                    date.fromisoformat(day_stops[0]["day_date"]),
                    len(day_stops),
                    sum(s["distance_from_previous_miles"] for s in day_stops),
                    sum(avg_sale_by_account.get(s["account_id"]) or 0 for s in day_stops),
                    suggested[rep_name]["stops_per_day"],
                    True,  # the suggestion only uses the rep's work days
                    # The suggestion only has one road path for the whole week.
                    None,
                    hours=suggested[rep_name]["day_hours"].get(day_stops[0]["day_date"]),
                )
            )
        routes[rep_name] = rep_routes
        days_by_rep[rep_name] = rep_days
        route_geometry[rep_name] = suggested[rep_name]["route_geometry"]
        totals_by_rep[rep_name] = {
            "stops": len(rep_stops),
            "miles": round(sum(s["distance_from_previous_miles"] for s in rep_stops), 1),
            "est_revenue": round(sum(avg_sale_by_account.get(s["account_id"]) or 0 for s in rep_stops), 2),
        }

    return {
        "week_start": week_start.isoformat(),
        "week_end": (week_start + timedelta(days=DAYS_IN_WEEK - 1)).isoformat(),
        # S-N3.1: how the miles and stop order were measured.
        "distances": "road" if week["road_distances"] else STRAIGHT_LINE,
        "routes": routes,
        "days_by_rep": days_by_rep,
        "route_geometry": route_geometry,
        "totals": {
            "by_rep": totals_by_rep,
            "overall": {
                "stops": sum(t["stops"] for t in totals_by_rep.values()),
                "miles": round(sum(t["miles"] for t in totals_by_rep.values()), 1),
                "est_revenue": round(sum(t["est_revenue"] for t in totals_by_rep.values()), 2),
            },
        },
        # Due accounts this suggestion leaves out, and why (S-3.2).
        "unscheduled": [
            {**u, "over_capacity_last_week": u["account_id"] in over_last_week} for u in week["unscheduled"]
        ],
    }


def list_weeks(db: Session) -> list[dict]:
    """Weeks for the week picker: every week that has a plan, plus this
    week and the plannable weeks ahead even before they have one.
    """
    current_week = week_start_for(_today())
    plans_by_week = {p.week_start: p for p in db.execute(select(RoutePlan)).scalars()}
    weeks = set(plans_by_week) | {current_week + timedelta(weeks=n) for n in range(WEEKS_AHEAD_LIMIT + 1)}

    result = []
    for week_start in sorted(weeks):
        plan = plans_by_week.get(week_start)
        result.append(
            {
                "week_start": week_start.isoformat(),
                "week_end": (week_start + timedelta(days=DAYS_IN_WEEK - 1)).isoformat(),
                "plan_id": plan.id if plan else None,
                "status": plan.status.value if plan else None,
                "is_current": week_start == current_week,
                "is_past": week_start < current_week,
            }
        )
    return result


def get_plan(db: Session, plan_id: int) -> RoutePlan:
    return _get_plan_or_raise(db, plan_id)


def add_stop(
    db: Session,
    plan_id: int,
    rep_id: int,
    account_id: int,
    position: int | None = None,
    day_date: date | None = None,
    activity_type: ActivityType | None = None,
    day_position: int | None = None,
) -> RoutePlan:
    """Adds a stop to a rep's week. With `day_date` it goes at the end of
    that day -- or, with `day_position` too, at that place in the day (1 =
    first), as a cover suggestion places it; with `position` (its place in
    the rep's whole week) it joins the day of the stop it lands next to;
    with none of them it goes on the rep's lightest remaining work day.
    """
    plan = _get_plan_or_raise(db, plan_id)
    _require_draft(plan)
    if day_date is not None:
        _require_day_in_week(plan, day_date)

    if db.get(Rep, rep_id) is None:
        raise ValueError(f"Rep {rep_id} not found")
    account = db.get(Account, account_id)
    if account is None:
        raise ValueError(f"Account {account_id} not found")
    if account.latitude is None or account.longitude is None:
        raise ValueError(f"{account.name} has no map location yet, so it can't be routed")

    existing = next((s for s in plan.stops if s.account_id == account_id), None)
    if existing is not None and not existing.removed:
        raise ValueError(f"{account.name} is already in this plan")

    if existing is not None:
        # Re-adding a removed stop brings back the original row (keeping
        # its history) rather than creating a duplicate.
        stop = existing
        stop.removed = False
        stop.rep_id = rep_id
    else:
        stop = RoutePlanStop(
            plan_id=plan.id,
            rep_id=rep_id,
            account_id=account_id,
            stop_order=0,
            locked=False,
            manually_added=True,
            removed=False,
        )
        db.add(stop)
        db.flush()

    rep_stops = [s for s in _active_rep_stops(plan, rep_id) if s.id != stop.id]
    insert_at = len(rep_stops)
    if day_date is not None:
        stop.day_date = day_date
        if day_position is not None:
            day_stops = [s for s in rep_stops if s.day_date == day_date]
            if 0 < day_position <= len(day_stops):
                insert_at = rep_stops.index(day_stops[day_position - 1])
    elif position is not None and rep_stops:
        insert_at = max(0, min(position - 1, len(rep_stops)))
        stop.day_date = rep_stops[min(insert_at, len(rep_stops) - 1)].day_date
    elif stop.day_date is None:
        stop.day_date = _lightest_day(db, plan, rep_id, rep_stops)
    if activity_type is not None:
        stop.activity_type = activity_type
    rep_stops.insert(insert_at, stop)
    _renumber(rep_stops)

    return _save(db, plan)


def update_stop(
    db: Session,
    plan_id: int,
    stop_id: int,
    locked: bool | None = None,
    position: int | None = None,
    day_date: date | None = None,
    activity_type: ActivityType | None = None,
) -> RoutePlan:
    """`day_date` moves the stop to the end of another day. `position` is
    its place in the rep's whole week (1-based); the stop joins the day
    of whichever stop holds that place now, so moving within a day keeps
    the day and moving past a day's edge crosses into the next one.

    A locked stop can't be moved; unlocking it in the same call (locked=False)
    lets the move through. `activity_type` only relabels the stop, so it is
    allowed on a locked stop too.
    """
    plan = _get_plan_or_raise(db, plan_id)
    _require_draft(plan)
    stop = _get_active_stop_or_raise(plan, stop_id)

    moving = position is not None or (day_date is not None and day_date != stop.day_date)
    if moving and locked is not False:
        _require_unlocked(stop, "move")

    if locked is not None:
        stop.locked = locked
    if activity_type is not None:
        stop.activity_type = activity_type

    if day_date is not None and day_date != stop.day_date:
        _require_day_in_week(plan, day_date)
        rep_stops = _active_rep_stops(plan, stop.rep_id)
        rep_stops.remove(stop)
        stop.day_date = day_date
        rep_stops.append(stop)
        _renumber(rep_stops)

    if position is not None:
        rep_stops = _active_rep_stops(plan, stop.rep_id)
        target = rep_stops[max(0, min(position - 1, len(rep_stops) - 1))]
        stop.day_date = target.day_date
        rep_stops.remove(stop)
        insert_at = max(0, min(position - 1, len(rep_stops)))
        rep_stops.insert(insert_at, stop)
        _renumber(rep_stops)

    return _save(db, plan)


def remove_stop(db: Session, plan_id: int, stop_id: int) -> RoutePlan:
    """Hides the stop rather than deleting it -- see RoutePlanStop.removed.
    A locked stop has to be unlocked first.
    """
    plan = _get_plan_or_raise(db, plan_id)
    _require_draft(plan)
    stop = _get_active_stop_or_raise(plan, stop_id)
    _require_unlocked(stop, "remove")

    stop.removed = True
    _renumber(_active_rep_stops(plan, stop.rep_id))

    return _save(db, plan)


def restore_stop(db: Session, plan_id: int, stop_id: int) -> RoutePlan:
    """Brings a removed stop back, at the end of the day it was on."""
    plan = _get_plan_or_raise(db, plan_id)
    _require_draft(plan)
    stop = _get_stop_or_raise(plan, stop_id)
    if not stop.removed:
        raise ValueError(f"Stop {stop_id} isn't removed")

    rep_stops = _active_rep_stops(plan, stop.rep_id)
    stop.removed = False
    if stop.day_date is None:
        stop.day_date = _lightest_day(db, plan, stop.rep_id, rep_stops)
    rep_stops.append(stop)
    _renumber(rep_stops)

    return _save(db, plan)


def _order_segment(
    segment: list[RoutePlanStop], use_osrm: bool, client: httpx.Client | None, start_lat: float, start_lon: float
) -> list[RoutePlanStop]:
    stop_dicts = [{"_stop": s, "latitude": s.account.latitude, "longitude": s.account.longitude} for s in segment]
    ordered = _nearest_neighbor_order(
        stop_dicts, use_osrm, client, start_lat=start_lat, start_lon=start_lon, number_stops=False
    )
    return [d["_stop"] for d in ordered]


def _reoptimize_rep_stops(
    rep_stops: list[RoutePlanStop], use_osrm: bool, client: httpx.Client | None
) -> list[RoutePlanStop]:
    """Locked stops are fixed anchors -- unlocked stops are only re-ordered
    within the segment between two anchors (or before the first / after
    the last), each segment's nearest-neighbor search starting from the
    previous anchor's coordinates (home base for the first segment). This
    keeps every locked stop's position AND presence intact (Specification
    5.2.2) while still meaningfully re-ordering the stops around it,
    rather than one flat pass that could crisscross back past a locked
    stop it already passed.
    """
    merged: list[RoutePlanStop] = []
    pending: list[RoutePlanStop] = []
    start_lat, start_lon = HOME_BASE_LAT, HOME_BASE_LON

    for stop in rep_stops:
        if not stop.locked:
            pending.append(stop)
            continue
        if pending:
            merged.extend(_order_segment(pending, use_osrm, client, start_lat, start_lon))
            pending = []
        merged.append(stop)
        start_lat, start_lon = stop.account.latitude, stop.account.longitude

    if pending:
        merged.extend(_order_segment(pending, use_osrm, client, start_lat, start_lon))

    return merged


def reoptimize_plan(db: Session, plan_id: int) -> RoutePlan:
    plan = _get_plan_or_raise(db, plan_id)
    _require_draft(plan)

    use_osrm = is_osrm_available()
    rep_ids = {s.rep_id for s in plan.stops if not s.removed}

    def _run(client: httpx.Client | None) -> None:
        # Each day is its own trip from Keel Farms, so each is re-ordered
        # on its own; re-optimizing never moves a stop to another day.
        for rep_id in rep_ids:
            merged: list[RoutePlanStop] = []
            for _, day_stops in groupby(_active_rep_stops(plan, rep_id), key=lambda s: s.day_date):
                merged.extend(_reoptimize_rep_stops(list(day_stops), use_osrm, client))
            _renumber(merged)

    if use_osrm:
        with httpx.Client(timeout=OSRM_TIMEOUT_SECONDS) as client:
            _run(client)
    else:
        _run(None)
    plan.built_with_road_distances = use_osrm

    return _save(db, plan)


def reset_plan(db: Session, plan_id: int) -> RoutePlan:
    """Discards every edit (added, removed, moved and locked stops) and
    rebuilds the draft from a fresh suggestion for its week.
    """
    plan = _get_plan_or_raise(db, plan_id)
    _require_draft(plan)

    plan.stops.clear()
    plan.unscheduled.clear()
    db.flush()
    _populate_from_suggestion(db, plan)

    return _save(db, plan)


def approve_plan(db: Session, plan_id: int) -> RoutePlan:
    plan = _get_plan_or_raise(db, plan_id)
    _require_draft(plan)
    plan.status = PlanStatus.APPROVED
    plan.approved_at = _now()
    return _save(db, plan)


def reopen_plan(db: Session, plan_id: int) -> RoutePlan:
    """Sends an approved plan back to draft so it can be edited again."""
    plan = _get_plan_or_raise(db, plan_id)
    _require_not_past(plan)
    if plan.status != PlanStatus.APPROVED:
        raise ValueError("Only an approved plan can be reopened")
    plan.status = PlanStatus.DRAFT
    plan.approved_at = None
    return _save(db, plan)


def _route_legs(
    stops: list[RoutePlanStop], use_osrm: bool, client: httpx.Client | None
) -> tuple[list[float], list[list[float]] | None]:
    """Miles for each leg (home base -> stop 1 -> stop 2 ...) and the road
    path for the map. Straight-line legs and no road path when OSRM is
    unavailable, matching generate_routes()'s fallback.
    """
    coords = [(HOME_BASE_LAT, HOME_BASE_LON)] + [(s.account.latitude, s.account.longitude) for s in stops]
    route = get_route_with_legs(coords, client=client) if use_osrm and stops else None
    if route is not None:
        return route["leg_miles"], [[lat, lon] for lat, lon in route["geometry"]]
    return [haversine_miles(*coords[i], *coords[i + 1]) for i in range(len(stops))], None


def _longest_increasing_run(values: list[int]) -> int:
    """Length of the longest increasing subsequence of `values`."""
    tails: list[int] = []
    for value in values:
        index = bisect_left(tails, value)
        if index == len(tails):
            tails.append(value)
        else:
            tails[index] = value
    return len(tails)


def _moved_count(active_stops: list[RoutePlanStop]) -> int:
    """The fewest suggested stops a manager must have moved to get from
    the original suggestion to this: every stop now on a different day,
    plus, within each day, the stops out of their original order. Moving
    one stop counts as one, however many others shift along because of
    it, and adding or removing a stop moves nothing.
    """
    suggested = [s for s in active_stops if s.original_stop_order is not None]
    stayed = sorted((s for s in suggested if s.day_date == s.original_day_date), key=_week_order)
    moved = len(suggested) - len(stayed)
    for _, same_day in groupby(stayed, key=lambda s: s.day_date):
        original_order = [s.original_stop_order for s in same_day]
        moved += len(original_order) - _longest_increasing_run(original_order)
    return moved


def _stop_reason(stop: RoutePlanStop, due: dict | None, week_end: date) -> str:
    if due is not None and due["due_date"] <= week_end:
        return due["reason"]
    if due is None:
        reason = "No standing schedule (on-demand) -- visit only if the customer asks."
    else:
        reason = f"Not due until {due['due_date']:%b %d}."
    return f"Added by a manager. {reason}" if stop.manually_added else reason


def serialize_plan(db: Session, plan: RoutePlan) -> dict:
    """Everything the Routes page shows for a plan: each rep's stops with
    distances, due dates and flags; road paths for the map; totals; what
    changed versus the original suggestion; and accounts that have come
    due since the plan was made.
    """
    current_week = week_start_for(_today())
    week_end = plan.week_start + timedelta(days=DAYS_IN_WEEK - 1)
    is_past = plan.week_start < current_week

    # One query for every stop's account, visits and rep, instead of one
    # per stop below. Held in a local so the loaded rows stay in the session.
    loaded_stops = db.execute(  # noqa: F841
        select(RoutePlanStop)
        .where(RoutePlanStop.plan_id == plan.id)
        .options(selectinload(RoutePlanStop.account).selectinload(Account.visits), selectinload(RoutePlanStop.rep))
    ).scalars().all()
    loaded_unscheduled = db.execute(  # noqa: F841
        select(RoutePlanUnscheduled)
        .where(RoutePlanUnscheduled.plan_id == plan.id)
        .options(selectinload(RoutePlanUnscheduled.account), selectinload(RoutePlanUnscheduled.rep))
    ).scalars().all()

    recommendations = recommend_daily_assignments(db, as_of=plan.as_of)
    due_by_account = due_stops_by_account(
        db, plan.as_of, planned_visits_before(db, plan.week_start), recommendations
    )
    avg_sale_by_account = {r["account_id"]: r["avg_sale_per_stop"] for r in recommendations}
    # For the route sheets' "why it's due" line: the routing grade where the
    # account is due, else the dashboard's (one recently visited).
    grade_by_account = {r["account_id"]: r["grade"] for r in recommendations}
    grade_by_account.update({account_id: due["grade"] for account_id, due in due_by_account.items() if due.get("grade")})

    active = [s for s in plan.stops if not s.removed]
    reps = sorted({s.rep.name for s in active})
    use_osrm = is_osrm_available()

    routes: dict[str, list[dict]] = {}
    route_geometry: dict[str, list[list[float]] | None] = {}
    totals_by_rep: dict[str, dict] = {}
    days_by_rep: dict[str, list[dict]] = {}
    weeks = rep_weeks(db, plan.week_start, DAYS_IN_WEEK)
    measured_straight: list = []
    all_reps = db.execute(select(Rep).order_by(Rep.name)).scalars().all()
    rep_name_by_id = {r.id: r.name for r in all_reps}

    def _build(client: httpx.Client | None) -> None:
        for rep_name in reps:
            rep_stops = sorted((s for s in active if s.rep.name == rep_name), key=_week_order)
            rep_week = weeks[rep_stops[0].rep_id]

            rep_routes: list[dict] = []
            rep_days: list[dict] = []
            week_geometry: list[list[float]] | None = []
            # Each day is its own trip out from Keel Farms, so miles and
            # the road path are worked out a day at a time.
            for day_number, (day_date, day_group) in enumerate(groupby(rep_stops, key=lambda s: s.day_date), start=1):
                day_stops = list(day_group)
                leg_miles, geometry = _route_legs(day_stops, use_osrm, client)
                if geometry is None:
                    # No road route for this day: its miles are straight-line.
                    measured_straight.append(day_date)
                    week_geometry = None
                elif week_geometry is not None:
                    week_geometry.extend(geometry)

                restrictions = [restrictions_of(s.account) for s in day_stops]
                # The rep's own hours that day (S-3.5), from their week.
                day_start, day_end = rep_week.hours_for(day_date) if day_date else (DAY_START, DEFAULT_DAY_END)
                arrival_times = arrivals(restrictions, leg_miles, day_start)
                last = day_stops[-1].account
                # The drive home, measured like the day's other legs.
                back_miles = _road_back_miles(
                    [{"latitude": last.latitude, "longitude": last.longitude}], use_osrm, client
                )
                back = back_at(restrictions, leg_miles, back_miles, day_start)
                for position, (stop, miles) in enumerate(zip(day_stops, leg_miles, strict=True), start=1):
                    account = stop.account
                    arrival = arrival_times[position - 1]
                    due = due_by_account.get(stop.account_id)
                    visited = any(plan.week_start <= v.visit_date <= week_end for v in account.visits)
                    still_due = due is not None and due["due_date"] <= week_end
                    rep_routes.append(
                        {
                            "stop_id": stop.id,
                            "account_id": stop.account_id,
                            "account_name": account.name,
                            "city": account.city,
                            # Where to find it, on the printed route sheet
                            # and in the CSV export.
                            "street_address": account.street_address,
                            "zip_code": account.zip_code,
                            "latitude": account.latitude,
                            "longitude": account.longitude,
                            "grade": grade_by_account.get(stop.account_id),
                            "last_visit_date": (
                                max(v.visit_date for v in account.visits).isoformat() if account.visits else None
                            ),
                            # Place in the rep's whole week, and within its day.
                            "stop_order": stop.stop_order,
                            "day": day_number,
                            "day_date": day_date.isoformat() if day_date else None,
                            "day_label": day_label(day_date) if day_date else None,
                            "day_stop_order": position,
                            "locked": stop.locked,
                            "manually_added": stop.manually_added,
                            "activity_type": stop.activity_type.value,
                            "distance_from_previous_miles": round(miles, 1),
                            "due_date": due["due_date"].isoformat() if due else None,
                            "reason": _stop_reason(stop, due, week_end),
                            "avg_sale_per_stop": avg_sale_by_account.get(stop.account_id),
                            # A real visit was logged this week -- done.
                            "visited_this_week": visited,
                            # Suggested, not yet visited, but no longer due this
                            # week (e.g. a pinned interval changed since).
                            "no_longer_due": not visited and not stop.manually_added and not still_due,
                            # Planned arrival and the store's restrictions (S-3.11).
                            "arrival_time": clock_label(arrival),
                            "receiving_hours": window_label(restrictions[position - 1]),
                            "restriction_broken": broken_restriction(restrictions[position - 1], day_date, arrival),
                            # Only a manager's add can put one here (S-3.4).
                            "outside_service_area_miles": _miles_if_outside(account),
                            # Another rep's account, covered this week (S-3.3:
                            # the account keeps its owner).
                            "covering_for": (
                                rep_name_by_id.get(account.rep_id) if account.rep_id != stop.rep_id else None
                            ),
                        }
                    )
                rep_days.append(
                    _day_summary(
                        day_number,
                        day_date,
                        len(day_stops),
                        sum(leg_miles),
                        sum(avg_sale_by_account.get(s.account_id) or 0 for s in day_stops),
                        rep_week.stops_per_day,
                        day_date is None or rep_week.works_on(day_date) or day_date in rep_week.days_off,
                        geometry,
                        day_date is not None and day_date in rep_week.days_off,
                        hours=day_hours_summary(day_start, day_end, back, sum(leg_miles) + back_miles),
                    )
                )
            routes[rep_name] = rep_routes
            days_by_rep[rep_name] = rep_days
            route_geometry[rep_name] = week_geometry
            totals_by_rep[rep_name] = {
                "stops": len(rep_stops),
                "miles": round(sum(d["miles"] for d in rep_days), 1),
                "est_revenue": round(sum(avg_sale_by_account.get(s.account_id) or 0 for s in rep_stops), 2),
            }

    if use_osrm:
        with httpx.Client(timeout=OSRM_TIMEOUT_SECONDS) as client:
            _build(client)
    else:
        _build(None)

    in_plan = {s.account_id for s in plan.stops}
    # Listed as unscheduled when the plan was made, unless the manager has
    # since put the account in the plan (each due account shows once) or
    # deactivated it -- e.g. an account outside the service area.
    over_last_week = set() if is_past else _over_capacity_last_week(db, plan.week_start)
    unscheduled = [
        {
            "account_id": u.account_id,
            "account_name": u.account.name,
            "city": u.account.city,
            "street_address": u.account.street_address,
            "zip_code": u.account.zip_code,
            "rep_id": u.rep_id,
            "rep_name": u.rep.name,
            "grade": u.grade,
            "due_date": u.due_date.isoformat(),
            "reason": u.reason.value,
            "reason_label": unscheduled_label(u.reason, u.detail),
            "detail": u.detail
            + (
                f" Now assigned to {rep_name_by_id.get(u.account.rep_id)} -- reset the plan to route it."
                if u.reason == UnscheduledReason.REP_INACTIVE and u.account.rep_id != u.rep_id
                else ""
            ),
            "over_capacity_last_week": u.account_id in over_last_week,
        }
        for u in plan.unscheduled
        if u.account_id not in in_plan and u.account.is_active
    ]
    listed = {u.account_id for u in plan.unscheduled}
    # Another rep with room, for each Over Capacity account of a draft the
    # manager can still edit (cover.py) -- accepted by adding the stop.
    over_capacity = [
        u.account
        for u in plan.unscheduled
        if u.reason == UnscheduledReason.OVER_CAPACITY and u.account_id not in in_plan and u.account.is_active
    ]
    editable = not is_past and plan.status == PlanStatus.DRAFT
    covers = (
        cover_suggestions(plan, over_capacity, all_reps, weeks, _today())
        if editable and over_capacity
        else {}
    )
    for entry in unscheduled:
        entry["cover_suggestion"] = covers.get(entry["account_id"])
    # Planned last week but not visited (once the data covers that week):
    # these lead the list, so a skipped stop is carried into this week.
    skipped = (
        set()
        if is_past
        else skipped_accounts(
            db,
            db.execute(
                select(RoutePlan).where(RoutePlan.week_start == plan.week_start - timedelta(days=DAYS_IN_WEEK))
            ).scalar_one_or_none(),
        )
    )
    newly_due = (
        []
        if is_past
        else sorted(
            (
                {
                    "account_id": due["account_id"],
                    "account_name": due["account_name"],
                    "city": due["city"],
                    "rep_name": due["rep_name"],
                    "due_date": due["due_date"].isoformat(),
                    "reason": due["reason"],
                    "skipped_last_week": account_id in skipped,
                    # Came due since, but can't be routed (no pin, too far,
                    # inactive rep) -- so adding it isn't offered.
                    "cannot_route": (
                        f"{unscheduled_label(due['unscheduled_reason'], due['unscheduled_detail'])}: {due['unscheduled_detail']}"
                        if "unscheduled_reason" in due
                        else None
                    ),
                }
                for account_id, due in due_by_account.items()
                if account_id not in in_plan and account_id not in listed and due["due_date"] <= week_end
            ),
            key=lambda d: (not d["skipped_last_week"], d["due_date"], d["account_name"]),
        )
    )

    removed = sorted((s for s in plan.stops if s.removed), key=lambda s: s.account.name)

    return {
        "id": plan.id,
        "week_start": plan.week_start.isoformat(),
        "week_end": week_end.isoformat(),
        "as_of": plan.as_of.isoformat(),
        "status": plan.status.value,
        "is_current": plan.week_start == current_week,
        "is_past": is_past,
        "editable": not is_past and plan.status == PlanStatus.DRAFT,
        "created_at": plan.created_at.isoformat(),
        "updated_at": plan.updated_at.isoformat(),
        "approved_at": plan.approved_at.isoformat() if plan.approved_at else None,
        # S-N3.1: how the miles shown were measured just now, and how the stop
        # order was worked out when the plan was made or re-optimized.
        "distances": "road" if use_osrm and not measured_straight else STRAIGHT_LINE,
        "stop_order_distances": (
            None if plan.built_with_road_distances is None else "road" if plan.built_with_road_distances else STRAIGHT_LINE
        ),
        "routes": routes,
        "days_by_rep": days_by_rep,
        "route_geometry": route_geometry,
        "totals": {
            "by_rep": totals_by_rep,
            "overall": {
                "stops": sum(t["stops"] for t in totals_by_rep.values()),
                "miles": round(sum(t["miles"] for t in totals_by_rep.values()), 1),
                "est_revenue": round(sum(t["est_revenue"] for t in totals_by_rep.values()), 2),
            },
        },
        "changes": {
            "added": sum(1 for s in active if s.manually_added),
            "removed": sum(1 for s in removed if not s.manually_added),
            "moved": sum(_moved_count([s for s in active if s.rep.name == r]) for r in reps),
        },
        "removed_stops": [
            {
                "stop_id": s.id,
                "account_id": s.account_id,
                "account_name": s.account.name,
                "city": s.account.city,
                "rep_name": s.rep.name,
                "manually_added": s.manually_added,
            }
            for s in removed
        ],
        "newly_due": newly_due,
        # None on a plan saved before the list was recorded: reset it to rebuild.
        "unscheduled": unscheduled if plan.unscheduled_recorded else None,
    }


def _miles_if_outside(account: Account) -> int | None:
    """How far a stop's account is from Keel Farms, if beyond the service radius."""
    if account.latitude is None or account.longitude is None:
        return None
    miles = haversine_miles(HOME_BASE_LAT, HOME_BASE_LON, account.latitude, account.longitude)
    return round(miles) if miles > SERVICE_RADIUS_MILES else None
