"""Recommendation engine for daily sales/delivery routing and assignment.

Two layers per account:

- The grade (grading.py) -- A/B/C/D in the sponsor's own terms, which
  decides how often the account is visited and whether it gets a route
  stop at all.
- The status below -- a per-stop performance diagnosis against the
  sponsor's $120/stop target (on target, below target, mostly zero-sale
  stops...), which explains *why* an account is where it is.

Rules-based rather than ML-based on purpose -- a manager needs to be able
to trust and explain the "why" behind each suggestion.
"""

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Account
from app.services.grading import (
    grade_account,
    grading_date,
    latest_grade_states,
    resolve_visit_interval_days,
    sales_by_account_for_year,
)
from app.services.policy import RECOMMENDATION_POLICY

# All set in recommendation_policy.json (S-N6.3).
# The target was confirmed with the sponsor at the 2026-09-17 meeting: a
# baseline goal, not necessarily what every current rep already averages --
# a long-tenured rep naturally runs well above it, and it's meant to matter
# most as a bar for any new reps the company brings on.
TARGET_SALE_PER_STOP = RECOMMENDATION_POLICY.target_sale_per_stop
# Averaging this multiple of the target is "well above" it.
WELL_ABOVE_TARGET_MULTIPLIER = RECOMMENDATION_POLICY.well_above_target_multiplier
LOOKBACK_DAYS = RECOMMENDATION_POLICY.lookback_days
CHRONIC_ZERO_RATE = RECOMMENDATION_POLICY.review_zero_sale_rate
# Stricter than CHRONIC_ZERO_RATE -- every single recent visit sold zero,
# not just most of them. Matches Specification 3.2.1's "on-demand" cadence:
# these accounts aren't worth a standing schedule at all, only a visit if
# the customer specifically asks for one.
ON_DEMAND_MIN_VISITS = RECOMMENDATION_POLICY.on_demand_min_visits


def period_bounds(
    db: Session,
    as_of: date | None = None,
    lookback_days: int = LOOKBACK_DAYS,
    start: date | None = None,
    end: date | None = None,
) -> tuple[date, date, date]:
    """(first day, last day, last day of the data) of the period the
    dashboard's figures cover (S-5.4): by default the last `lookback_days`
    of data -- counted back from the latest visit, so an export that's a few
    weeks old doesn't make accounts look idle (see grading_date) -- or the
    days from `start` to `end`, either of which defaults to that."""
    if lookback_days <= 0:
        raise ValueError("lookback_days must be positive")
    as_of = as_of or datetime.now(tz=timezone.utc).date()
    data_as_of = grading_date(db, as_of)
    last = end or data_as_of
    first = start or last - timedelta(days=lookback_days)
    if first > last:
        raise ValueError("The period has to start on or before the day it ends")
    return first, last, data_as_of


def recommend_daily_assignments(
    db: Session,
    as_of: date | None = None,
    lookback_days: int = LOOKBACK_DAYS,
    start: date | None = None,
    end: date | None = None,
) -> list[dict]:
    """One row per active account visited in the period (period_bounds),
    with its figures for that period, its status and its grade. Grades are
    the account's current ones (150 days, grading.py), not the period's."""
    as_of = as_of or datetime.now(tz=timezone.utc).date()
    cutoff, period_end, data_as_of = period_bounds(db, as_of, lookback_days, start, end)

    accounts = db.execute(
        select(Account)
        .where(Account.is_active)
        .options(selectinload(Account.visits), selectinload(Account.rep))
    ).scalars().all()
    last_year_sales = sales_by_account_for_year(db, as_of.year - 1)
    grade_states = latest_grade_states(db, as_of=data_as_of)
    results = []

    for account in accounts:
        recent_visits = [v for v in account.visits if cutoff <= v.visit_date <= period_end]
        if not recent_visits:
            continue

        sale_amounts = [v.sale_amount for v in recent_visits]
        avg_sale = sum(sale_amounts) / len(sale_amounts)
        zero_count = sum(1 for s in sale_amounts if s == 0)
        zero_rate = zero_count / len(sale_amounts)
        # Some real (Mobisoft-imported) visits have no dwell time at all --
        # average only over the ones that do, rather than treating missing
        # as zero.
        known_dwells = [v.dwell_minutes for v in recent_visits if v.dwell_minutes is not None]
        avg_dwell_minutes = sum(known_dwells) / len(known_dwells) if known_dwells else None

        recent_sorted = sorted(recent_visits, key=lambda v: v.visit_date)
        last_two = recent_sorted[-2:]
        chronic_zero = len(last_two) == 2 and all(v.sale_amount == 0 for v in last_two)

        if zero_count == len(recent_visits) and len(recent_visits) >= ON_DEMAND_MIN_VISITS:
            recommendation = "on_demand"
            reason = (
                f"All {len(recent_visits)} stops in the last {lookback_days} days sold zero -- "
                "not worth a standing schedule. Visit only if the customer specifically asks."
            )
        elif chronic_zero or zero_rate >= CHRONIC_ZERO_RATE:
            recommendation = "review"
            reason = (
                f"{zero_count} of last {len(recent_visits)} stops sold zero "
                f"({zero_rate:.0%}) -- consider reducing visit frequency, "
                "reassigning, or dropping this account from the route."
            )
        elif avg_sale >= TARGET_SALE_PER_STOP * WELL_ABOVE_TARGET_MULTIPLIER:
            recommendation = "increase_frequency"
            reason = (
                f"Averaging ${avg_sale:.0f}/stop, well above the "
                f"${TARGET_SALE_PER_STOP:.0f} target -- consider visiting "
                "more often or prioritizing for upsell."
            )
        elif avg_sale >= TARGET_SALE_PER_STOP:
            recommendation = "maintain"
            reason = (
                f"Averaging ${avg_sale:.0f}/stop, at or above the "
                f"${TARGET_SALE_PER_STOP:.0f} target."
            )
        else:
            recommendation = "below_target"
            reason = (
                f"Averaging ${avg_sale:.0f}/stop, below the "
                f"${TARGET_SALE_PER_STOP:.0f} target -- worth re-evaluating "
                "placement or approach."
            )

        # The account's real last visit -- from all its visits, as route
        # planning takes it (routing._due_stop), not just the period's.
        last_visit_date = max(v.visit_date for v in account.visits)
        # The grade decides the cadence. Call Only / Drop accounts have no
        # standing schedule and so no "next due" date -- unless a manager
        # pinned an interval anyway (see resolve_visit_interval_days).
        grade = grade_account(account, data_as_of, last_year_sales.get(account.id), grade_states.get(account.id))
        interval_days = resolve_visit_interval_days(account, grade)
        next_visit_due = None if interval_days is None else last_visit_date + timedelta(days=interval_days)
        # S-2.4: days past the cadence, against the real calendar (as route
        # planning's due dates are); 0 = not overdue, None = no cadence (D).
        days_overdue = None if next_visit_due is None else max(0, (as_of - next_visit_due).days)

        results.append(
            {
                "account_id": account.id,
                "account_name": account.name,
                "city": account.city,
                "street_address": account.street_address,
                "latitude": account.latitude,
                "longitude": account.longitude,
                "rep_name": account.rep.name,
                # Null when the account has no QuickBooks history for last
                # year (new account, or not matched to a QuickBooks customer).
                "last_year_sales": last_year_sales.get(account.id),
                "avg_sale_per_stop": round(avg_sale, 2),
                "zero_sale_rate": round(zero_rate, 2),
                "avg_dwell_minutes": round(avg_dwell_minutes, 1) if avg_dwell_minutes is not None else None,
                "visits_in_window": len(recent_visits),
                # Exact counts for the period, so the dashboard's totals are
                # sums over the accounts shown (S-5.1-5.4), never an average
                # of averages.
                "total_sales": round(sum(sale_amounts), 2),
                "zero_sale_stops": zero_count,
                "new_pod_visits": sum(1 for v in recent_visits if v.is_new_pod),
                "grade": grade.grade,
                "grade_action": grade.action,
                "service_frequency": grade.service_frequency,
                "monthly_sales": grade.monthly_sales,
                "grade_reason": grade.reason,
                "grade_flag": grade.flag,
                "recommendation": recommendation,
                "reason": reason,
                "recommended_visit_interval_days": interval_days,
                "next_visit_due": next_visit_due.isoformat() if next_visit_due else None,
                "last_visit_date": last_visit_date.isoformat(),
                "days_overdue": days_overdue,
                # Specification 3.2.2 -- raw override fields plus the
                # resolved value actually used, so a manager/frontend can't
                # mistake "stored" for "acted on" (override_weekday isn't
                # enforced by generate_routes() -- see its docstring).
                "override_interval_days": account.override_interval_days,
                "override_weekday": account.override_weekday,
                "effective_interval_days": interval_days,
                "override_weekday_enforced": False,
            }
        )

    results.sort(key=lambda r: r["avg_sale_per_stop"], reverse=True)
    return results
