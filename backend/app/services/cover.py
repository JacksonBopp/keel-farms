"""Another rep with room for an account its own rep has none for (S-3.7,
BO-1): a suggestion on each Over Capacity account of a draft plan, which a
manager accepts by adding the stop -- nothing moves on its own.

The account keeps its owner (S-3.3): the other rep covers that one visit.
A day can take it if the rep normally works that weekday, isn't marked
off, has fewer stops than a normal day (rep_schedule.py), and the account
fits its receiving hours and blocked days there; the day's loop must stay
within MAX_DAY_LOOP_MILES and the detour within MAX_COVER_DETOUR_MILES
(routing_policy.json). Of the days that can, the one adding the fewest
miles wins. Miles are straight-line, the same estimate route generation
uses to split days; suggestions are worked out each time the plan is shown,
so they follow the manager's edits.
"""

from datetime import date, timedelta

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.models import Account, Rep, RoutePlan
from app.services.arrival import restrictions_of
from app.services.distance import haversine_miles
from app.services.policy import ROUTING_POLICY
from app.services.rep_schedule import DEFAULT_SCHEDULE, RepSchedule
from app.services.routing import MAX_DAY_LOOP_MILES, _fits, _straight_legs, day_label

MAX_COVER_DETOUR_MILES = ROUTING_POLICY.max_cover_detour_miles
DAYS_IN_WEEK = 7


def _as_stop(account: Account) -> dict:
    return {"latitude": account.latitude, "longitude": account.longitude, **restrictions_of(account)}


def _loop_miles(stops: list[dict]) -> float:
    """Straight-line miles from Keel Farms through `stops`, in order, and back."""
    if not stops:
        return 0.0
    back = haversine_miles(stops[-1]["latitude"], stops[-1]["longitude"], HOME_BASE_LAT, HOME_BASE_LON)
    return sum(_straight_legs(stops)) + back


def cover_suggestions(
    plan: RoutePlan,
    accounts: list[Account],
    reps: list[Rep],
    schedules: dict[int, RepSchedule],
    days_off: dict[int, set[date]],
    today: date,
) -> dict[int, dict | None]:
    """For each of `accounts` (by id): the rep, day and place in that day
    that covers it for the fewest extra miles, or None if no other active
    rep has room nearby this week. Days already gone by aren't offered."""
    week = [plan.week_start + timedelta(days=i) for i in range(DAYS_IN_WEEK)]
    by_day: dict[tuple[int, date], list[dict]] = {}
    for stop in sorted((s for s in plan.stops if not s.removed), key=lambda s: s.stop_order):
        if stop.day_date is not None:
            by_day.setdefault((stop.rep_id, stop.day_date), []).append(_as_stop(stop.account))

    suggestions: dict[int, dict | None] = {}
    for account in accounts:
        candidate = _as_stop(account)
        best: tuple[tuple, Rep, date, int, float] | None = None
        for rep in reps:
            if not rep.is_active or rep.id == account.rep_id:
                continue
            schedule = schedules.get(rep.id, DEFAULT_SCHEDULE)
            for day in week:
                if day < today or day.weekday() not in schedule.weekdays or day in days_off.get(rep.id, ()):
                    continue
                stops = by_day.get((rep.id, day), [])
                if len(stops) >= schedule.stops_per_day:
                    continue
                base = _loop_miles(stops)
                for position in range(len(stops) + 1):
                    trial = [*stops[:position], candidate, *stops[position:]]
                    miles = _loop_miles(trial)
                    extra = miles - base
                    if miles > MAX_DAY_LOOP_MILES or extra > MAX_COVER_DETOUR_MILES or not _fits(trial, day):
                        continue
                    key = (round(extra, 6), rep.name, day, position)
                    if best is None or key < best[0]:
                        best = (key, rep, day, position, extra)
        if best is None:
            suggestions[account.id] = None
            continue
        _, rep, day, position, extra = best
        suggestions[account.id] = {
            "rep_id": rep.id,
            "rep_name": rep.name,
            "day_date": day.isoformat(),
            "day_label": day_label(day),
            # Its place in that day, 1 = first -- add_stop's day_position.
            "day_position": position + 1,
            "extra_miles": round(extra, 1),
        }
    return suggestions
