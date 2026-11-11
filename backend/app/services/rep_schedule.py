"""Each rep's working pattern, inferred from their own check-in history.

Nobody has written down which days each rep works or how many stops they
can fit in a day -- but Mobisoft records every visit, so it's visible:
one rep works Monday-Friday at about 10-12 stops a day, another three
days a week. Routing uses this so a plan matches how each rep actually works,
instead of assuming everyone runs a full five-day week.

These are estimates to confirm with the sponsor, not rules: the recent
window (not all-time) is used so a rep whose schedule changed is picked
up, and a rep with too little history falls back to a standard week.
"""

import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Rep, Visit
from app.services.policy import ROUTING_POLICY

# All set in routing_policy.json ("rep_schedule"), S-N6.3.
SCHEDULE_LOOKBACK_DAYS = ROUTING_POLICY.schedule_lookback_days
# A weekday counts as a "usual" work day if the rep worked it in at least
# this share of the weeks they worked at all.
USUAL_WEEKDAY_SHARE = ROUTING_POLICY.usual_weekday_share
MIN_WORKED_DAYS = ROUTING_POLICY.min_worked_days  # less history than this -> default schedule

DEFAULT_WEEKDAYS = ROUTING_POLICY.default_weekdays  # Monday-Friday
DEFAULT_STOPS_PER_DAY = ROUTING_POLICY.default_stops_per_day
WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


@dataclass(frozen=True)
class RepSchedule:
    weekdays: tuple[int, ...]  # 0 = Monday
    stops_per_day: int  # a full but normal day: 75th percentile of worked days
    typical_stops_per_day: int  # median
    worked_days: int  # how much history this is based on
    inferred: bool  # False = not enough history, using the default

    @property
    def days_per_week(self) -> int:
        return len(self.weekdays)

    @property
    def weekly_capacity(self) -> int:
        return self.days_per_week * self.stops_per_day

    def describe(self) -> str:
        days = "/".join(WEEKDAY_NAMES[d] for d in self.weekdays)
        if not self.inferred:
            return f"Not enough check-in history yet -- assuming {days}, about {self.stops_per_day} stops a day."
        return (
            f"Usually works {days}, about {self.typical_stops_per_day}-{self.stops_per_day} stops a day "
            f"(from {self.worked_days} work days in the last {SCHEDULE_LOOKBACK_DAYS} days of check-ins)."
        )


DEFAULT_SCHEDULE = RepSchedule(DEFAULT_WEEKDAYS, DEFAULT_STOPS_PER_DAY, DEFAULT_STOPS_PER_DAY, 0, False)


def _percentile(values: list[int], share: float) -> int:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * share))]


def infer_schedule(visit_dates: list) -> RepSchedule:
    """visit_dates: one entry per visit (so a day with 10 stops appears 10x)."""
    if not visit_dates:
        return DEFAULT_SCHEDULE
    latest = max(visit_dates)
    recent = [d for d in visit_dates if d > latest - timedelta(days=SCHEDULE_LOOKBACK_DAYS)]
    stops_by_day = Counter(recent)
    # Weekend check-ins are rare one-offs (events), not a work pattern.
    workdays = {d: n for d, n in stops_by_day.items() if d.weekday() < 5}
    if len(workdays) < MIN_WORKED_DAYS:
        return DEFAULT_SCHEDULE

    weeks: dict[tuple[int, int], set[int]] = defaultdict(set)
    for d in workdays:
        weeks[d.isocalendar()[:2]].add(d.weekday())
    weekday_weeks = Counter(wd for days in weeks.values() for wd in days)
    usual = tuple(sorted(wd for wd, n in weekday_weeks.items() if n / len(weeks) >= USUAL_WEEKDAY_SHARE))
    # Keep the count of days the rep really averages per week, even if no
    # single weekday clears the share (an irregular schedule).
    days_per_week = max(1, round(statistics.median(len(days) for days in weeks.values())))
    if len(usual) != days_per_week:
        usual = tuple(sorted(wd for wd, _ in weekday_weeks.most_common(days_per_week)))

    counts = list(workdays.values())
    return RepSchedule(
        weekdays=usual,
        stops_per_day=max(1, _percentile(counts, 0.75)),
        typical_stops_per_day=max(1, round(statistics.median(counts))),
        worked_days=len(workdays),
        inferred=True,
    )


def rep_schedules(db: Session) -> dict[int, RepSchedule]:
    dates_by_rep: dict[int, list] = defaultdict(list)
    for rep_id, visit_date in db.execute(select(Visit.rep_id, Visit.visit_date)):
        dates_by_rep[rep_id].append(visit_date)
    return {rep.id: infer_schedule(dates_by_rep.get(rep.id, [])) for rep in db.execute(select(Rep)).scalars()}
