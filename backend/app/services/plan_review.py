"""How a planned week went: the approved stops against the visits Mobisoft
logged for that week.

A plan is a promise; the Mobisoft export says what happened. Comparing the
two per rep -- planned stops visited, planned stops skipped, accounts
visited that weren't on the plan, and what was sold -- gives the manager a
completion rate they've never had, and names the stops to carry into the
next week.

Mobisoft arrives as a periodic export, so the data can end before the week
does. The review says how far the data reaches and only calls a stop
skipped once the data covers the whole week; before then, a stop without
a visit is "not visited yet".
"""

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.db.models import RoutePlan, RoutePlanStop, Visit
from app.services.routing import day_label

DAYS_IN_WEEK = 7


def data_through(db: Session) -> date | None:
    """The last day the imported visits reach."""
    return db.execute(select(func.max(Visit.visit_date))).scalar()


def _coverage(week_start: date, week_end: date, through: date | None) -> str:
    if through is None or through < week_start:
        return "none"
    return "complete" if through >= week_end else "partial"


def skipped_accounts(db: Session, plan: RoutePlan | None) -> set[int]:
    """Accounts planned for `plan`'s week that weren't visited that week,
    once the imported data covers the whole week (otherwise none are known
    to be skipped yet)."""
    if plan is None:
        return set()
    week_end = plan.week_start + timedelta(days=DAYS_IN_WEEK - 1)
    if _coverage(plan.week_start, week_end, data_through(db)) != "complete":
        return set()
    planned = {s.account_id for s in plan.stops if not s.removed}
    visited = set(
        db.execute(
            select(Visit.account_id).where(
                Visit.account_id.in_(planned), Visit.visit_date >= plan.week_start, Visit.visit_date <= week_end
            )
        ).scalars()
    )
    return planned - visited


def review_plan(db: Session, plan: RoutePlan) -> dict:
    """Per rep and overall: planned stops visited and skipped, off-plan
    visits, and sales logged in the plan's week, from the imported visits."""
    week_end = plan.week_start + timedelta(days=DAYS_IN_WEEK - 1)
    through = data_through(db)
    coverage = _coverage(plan.week_start, week_end, through)

    stops = (
        db.execute(
            select(RoutePlanStop)
            .where(RoutePlanStop.plan_id == plan.id, RoutePlanStop.removed.is_(False))
            .options(selectinload(RoutePlanStop.account), selectinload(RoutePlanStop.rep))
        )
        .scalars()
        .all()
    )
    visits = (
        db.execute(
            select(Visit)
            .where(Visit.visit_date >= plan.week_start, Visit.visit_date <= week_end)
            .options(selectinload(Visit.account), selectinload(Visit.rep))
        )
        .scalars()
        .all()
    )
    visited_accounts = {v.account_id for v in visits}
    planned_accounts = {s.account_id for s in stops}

    reps = sorted({s.rep.name for s in stops} | {v.rep.name for v in visits})
    by_rep = []
    for rep in reps:
        rep_stops = [s for s in stops if s.rep.name == rep]
        rep_visits = [v for v in visits if v.rep.name == rep]
        visited = [s for s in rep_stops if s.account_id in visited_accounts]
        off_plan = sorted({v.account.name for v in rep_visits if v.account_id not in planned_accounts})
        by_rep.append(
            {
                "rep_name": rep,
                "planned": len(rep_stops),
                "visited": len(visited),
                "not_visited": len(rep_stops) - len(visited),
                # Share of planned stops visited; None with nothing planned.
                "completion": round(len(visited) / len(rep_stops), 3) if rep_stops else None,
                "off_plan_visits": len(off_plan),
                "off_plan_accounts": off_plan,
                "visits_logged": len(rep_visits),
                "zero_sale_visits": sum(1 for v in rep_visits if v.sale_amount == 0),
                "sales_logged": round(sum(v.sale_amount for v in rep_visits), 2),
            }
        )

    # By rep, then in the order the days were driven (by date, not label).
    missed = sorted(
        (s for s in stops if s.account_id not in visited_accounts),
        key=lambda s: (s.rep.name, s.day_date or date.max, s.account.name),
    )
    not_visited = [
        {
            "account_id": s.account_id,
            "account_name": s.account.name,
            "city": s.account.city,
            "rep_name": s.rep.name,
            "day_label": day_label(s.day_date) if s.day_date else None,
        }
        for s in missed
    ]
    planned_total = sum(r["planned"] for r in by_rep)
    visited_total = sum(r["visited"] for r in by_rep)
    return {
        "plan_id": plan.id,
        "week_start": plan.week_start.isoformat(),
        "week_end": week_end.isoformat(),
        "status": plan.status.value,
        "data_through": through.isoformat() if through else None,
        # none: no visits imported for this week yet; partial: the data ends
        # mid-week, so a stop without a visit may still happen; complete.
        "coverage": coverage,
        "by_rep": by_rep,
        "overall": {
            "planned": planned_total,
            "visited": visited_total,
            "completion": round(visited_total / planned_total, 3) if planned_total else None,
            "off_plan_visits": sum(r["off_plan_visits"] for r in by_rep),
            "sales_logged": round(sum(r["sales_logged"] for r in by_rep), 2),
        },
        # Skipped once the data covers the week; "not visited yet" before.
        "not_visited": not_visited,
    }
