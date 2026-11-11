"""Each rep's week as route planning uses it (S-3.5, S-3.10): the days they
work, the hours of each, and how many stops fit in a day.

A manager sets it in two places:
  - the rep's standard week, on the Reps screen: the weekdays they work,
    their hours, and the most stops in a day (Rep.standard_*);
  - this week's setup, on the Routes page: a day off (RepDayOff), or a day
    worked with its own hours (RepWorkDay) -- a day outside the standard
    week, or a shorter or longer one.

For each day of the window, the first of these that applies:
  1. a day off: not working;
  2. a day set to work this week: working, with its hours (or the standard ones);
  3. the standard week, if the manager has set one;
  4. otherwise the weekdays estimated from the rep's check-ins
     (rep_schedule.py) -- labelled "estimated", for the manager to confirm.

Stops per day are the manager's number, else the estimate. Hours are the
standard ones, else routing_policy.json's day_start to default_day_end.
A rep's week holds as many stops as their work days times their stops per
day (S-3.7 decides which due accounts don't fit), and each day must be
back at Keel Farms by its end time (routing._fits).
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Rep, RepDayOff, RepWorkDay, Visit
from app.services.policy import ROUTING_POLICY
from app.services.rep_schedule import (
    DEFAULT_SCHEDULE,
    WEEKDAY_NAMES,
    RepSchedule,
    infer_schedule,
    rep_schedules,
)
from app.services.reps import WORKABLE_WEEKDAYS, RepNotFoundError, days_off_by_rep

DAY_START = ROUTING_POLICY.day_start
DEFAULT_DAY_END = ROUTING_POLICY.default_day_end

# Where a work day comes from, for the Routes page's setup grid.
THIS_WEEK = "this_week"
STANDARD = "standard"
ESTIMATED = "estimated"


class InvalidWorkDayError(ValueError):
    pass


@dataclass(frozen=True)
class WorkDay:
    day: date
    start: time
    end: time
    source: str  # THIS_WEEK, STANDARD or ESTIMATED


@dataclass(frozen=True)
class RepWeek:
    work_days: tuple[WorkDay, ...]  # in date order, days off left out
    stops_per_day: int
    # The rep's usual weekdays (0 = Monday): the standard week's, or the estimate's.
    weekdays: tuple[int, ...]
    days_estimated: bool  # no standard week: the usual days come from check-ins
    stops_estimated: bool  # no manager-set stop limit: it comes from check-ins
    estimate: RepSchedule
    days_off: frozenset[date] = field(default_factory=frozenset)
    # The rep's standard hours (or the policy's), for a day not set this week.
    start: time = DAY_START
    end: time = DEFAULT_DAY_END

    @property
    def dates(self) -> list[date]:
        return [w.day for w in self.work_days]

    @property
    def capacity(self) -> int:
        return len(self.work_days) * self.stops_per_day

    def works_on(self, day: date) -> bool:
        return self.work_day(day) is not None

    def work_day(self, day: date) -> WorkDay | None:
        return next((w for w in self.work_days if w.day == day), None)

    def hours_for(self, day: date) -> tuple[time, time]:
        """The day's hours: its own if the rep works it, else the standard
        ones (a manager can still put a stop on any day)."""
        work_day = self.work_day(day)
        return (work_day.start, work_day.end) if work_day else (self.start, self.end)

    def describe(self) -> str:
        days = "/".join(WEEKDAY_NAMES[w.day.weekday()] for w in self.work_days) or "no days"
        text = f"Works {days} this week, up to {self.stops_per_day} stops a day."
        estimated = [
            part
            for part, flag in (("work days", self.days_estimated), ("stops a day", self.stops_estimated))
            if flag
        ]
        if not estimated:
            return text
        return f"{text} The {' and '.join(estimated)} are estimated from check-ins: {self.estimate.describe()}"


def build_week(
    window: list[date],
    estimate: RepSchedule = DEFAULT_SCHEDULE,
    days_off: Iterable[date] = (),
    set_days: dict[date, RepWorkDay] | None = None,
    standard_weekdays: Iterable[int] | None = None,
    standard_start: time | None = None,
    standard_end: time | None = None,
    max_stops_per_day: int | None = None,
) -> RepWeek:
    """The rep's week over `window` -- see the module docstring for the order."""
    set_days = set_days or {}
    days_off = frozenset(d for d in days_off if d in window)
    has_standard = standard_weekdays is not None
    weekdays = tuple(sorted(set(standard_weekdays))) if has_standard else estimate.weekdays
    start, end = standard_start or DAY_START, standard_end or DEFAULT_DAY_END

    usual = [d for d in window if d.weekday() in weekdays]
    if not has_standard and not usual:
        # A short window can miss every estimated weekday; plan its first day
        # rather than none (a manager-set week is taken as it is).
        usual = window[:1]

    work_days = []
    for day in window:
        if day in days_off:
            continue
        row = set_days.get(day)
        if row is not None:
            work_days.append(WorkDay(day, row.start or start, row.end or end, THIS_WEEK))
        elif day in usual:
            work_days.append(WorkDay(day, start, end, STANDARD if has_standard else ESTIMATED))
    return RepWeek(
        work_days=tuple(work_days),
        stops_per_day=max_stops_per_day or estimate.stops_per_day,
        weekdays=weekdays,
        days_estimated=not has_standard,
        stops_estimated=max_stops_per_day is None,
        estimate=estimate,
        days_off=days_off,
        start=start,
        end=end,
    )


def _week_for(rep: Rep, window, estimate, days_off, set_days) -> RepWeek:
    return build_week(
        window,
        estimate,
        days_off,
        set_days,
        rep.standard_weekdays,
        rep.standard_start,
        rep.standard_end,
        rep.max_stops_per_day,
    )


def rep_weeks(db: Session, start: date, days: int) -> dict[int, RepWeek]:
    """rep id -> their week over the `days` days from `start`, for every rep."""
    window = [start + timedelta(days=i) for i in range(days)]
    estimates = rep_schedules(db)
    off = days_off_by_rep(db, window[0], window[-1])
    set_days: dict[int, dict[date, RepWorkDay]] = {}
    for row in db.execute(
        select(RepWorkDay).where(RepWorkDay.day >= window[0], RepWorkDay.day <= window[-1])
    ).scalars():
        set_days.setdefault(row.rep_id, {})[row.day] = row
    return {
        rep.id: _week_for(
            rep, window, estimates.get(rep.id, DEFAULT_SCHEDULE), off.get(rep.id, ()), set_days.get(rep.id, {})
        )
        for rep in db.execute(select(Rep)).scalars()
    }


def _clock(value: time) -> str:
    return value.strftime("%H:%M")


def week_setup(db: Session, week_start: date, days: int) -> list[dict]:
    """The Routes page's "Who's working this week" grid: every active rep,
    each day of the week with whether they work it, its hours and why."""
    window = [week_start + timedelta(days=i) for i in range(days)]
    weeks = rep_weeks(db, week_start, days)
    reps = db.execute(select(Rep).where(Rep.is_active).order_by(Rep.name)).scalars()
    result = []
    for rep in reps:
        week = weeks[rep.id]
        by_day = {w.day: w for w in week.work_days}
        start, end = rep.standard_start or DAY_START, rep.standard_end or DEFAULT_DAY_END
        result.append(
            {
                "rep_id": rep.id,
                "rep_name": rep.name,
                "stops_per_day": week.stops_per_day,
                "capacity": week.capacity,
                "days_estimated": week.days_estimated,
                "stops_estimated": week.stops_estimated,
                "description": week.describe(),
                "days": [
                    {
                        "day_date": day.isoformat(),
                        "working": day in by_day,
                        "start": _clock(by_day[day].start if day in by_day else start),
                        "end": _clock(by_day[day].end if day in by_day else end),
                        # day_off, this_week, standard, estimated -- or None:
                        # not one of the rep's days, nothing set.
                        "source": "day_off" if day in week.days_off else (by_day[day].source if day in by_day else None),
                    }
                    for day in window
                ],
            }
        )
    return result


def _usual_weekdays(db: Session, rep: Rep) -> tuple[int, ...]:
    if rep.standard_weekdays is not None:
        return tuple(rep.standard_weekdays)
    dates = db.execute(select(Visit.visit_date).where(Visit.rep_id == rep.id)).scalars().all()
    return infer_schedule(list(dates)).weekdays


def set_work_day(
    db: Session, rep_id: int, day: date, working: bool, start: time | None = None, end: time | None = None
) -> None:
    """This week's setup for one rep and day: off (a day off, S-3.10), or
    working with these hours -- None = the rep's standard hours. Working a
    usual day at the standard hours is no override at all, so it is stored
    as nothing. The suggested route follows at once; a saved plan follows on
    "Reset to suggested"."""
    rep = db.get(Rep, rep_id)
    if rep is None:
        raise RepNotFoundError(f"No rep with id {rep_id}")
    if day.weekday() not in WORKABLE_WEEKDAYS:
        raise InvalidWorkDayError("Route plans run Monday to Saturday")
    standard_start, standard_end = rep.standard_start or DAY_START, rep.standard_end or DEFAULT_DAY_END
    day_off = next((d for d in rep.days_off if d.day == day), None)
    row = next((w for w in rep.work_days if w.day == day), None)

    if not working:
        if row is not None:
            rep.work_days.remove(row)
        if day_off is None:
            rep.days_off.append(RepDayOff(day=day))
        db.commit()
        return

    start = None if start == standard_start else start
    end = None if end == standard_end else end
    if (start or standard_start) >= (end or standard_end):
        raise InvalidWorkDayError("The day has to end after it starts")
    if day_off is not None:
        rep.days_off.remove(day_off)
    if start is None and end is None and day.weekday() in _usual_weekdays(db, rep):
        if row is not None:
            rep.work_days.remove(row)
    elif row is None:
        rep.work_days.append(RepWorkDay(day=day, start=start, end=end))
    else:
        row.start, row.end = start, end
    db.commit()


def clear_work_day(db: Session, rep_id: int, day: date) -> None:
    """Back to the rep's standard week (or estimate) for `day`."""
    rep = db.get(Rep, rep_id)
    if rep is None:
        raise RepNotFoundError(f"No rep with id {rep_id}")
    for rows in (rep.days_off, rep.work_days):
        for row in [r for r in rows if r.day == day]:
            rows.remove(row)
    db.commit()
