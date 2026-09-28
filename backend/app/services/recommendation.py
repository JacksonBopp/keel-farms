"""Recommendation engine for daily sales/delivery routing and assignment.

Rules-based v1: ranks accounts by recent sales performance against the
sponsor's $120/stop target, and flags accounts trending toward zero-sale
stops so managers can see the reasoning behind each recommendation, not
just a bare ranking.

This intentionally starts rules-based rather than ML-based -- there isn't
enough labeled history yet to train a model, and a manager needs to be
able to trust and explain the "why" behind each suggestion.
"""

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Account

# Confirmed with the sponsor at the 2026-09-17 meeting: this is a baseline
# goal, not necessarily what every current rep already averages -- a
# long-tenured rep like Carlos naturally runs well above it, and it's
# meant to matter most as a bar for any new reps the company brings on.
TARGET_SALE_PER_STOP = 120.0
LOOKBACK_DAYS = 90
CHRONIC_ZERO_RATE = 0.4
# Stricter than CHRONIC_ZERO_RATE -- every single recent visit sold zero,
# not just most of them. Matches Specification 3.2.1's "on-demand" cadence:
# these accounts aren't worth a standing schedule at all, only a visit if
# the customer specifically asks for one.
ON_DEMAND_MIN_VISITS = 2

# How often an account should be visited, in days, based on its current
# recommendation category -- the sponsor's "recommend/decide how often an
# account should be visited, based on data" dashboard requirement.
# Accounts flagged for review are deprioritized (visited less) rather
# than dropped outright -- a manager should decide whether to actually
# cut them. Shared with routing.py (which uses it to build the actual
# route due-dates) so the two can't drift out of sync with each other.
# "on_demand" has no entry here on purpose -- see recommend_daily_assignments.
VISIT_INTERVAL_DAYS = {
    "increase_frequency": 7,
    "maintain": 14,
    "below_target": 14,
    "review": 30,
}
DEFAULT_INTERVAL_DAYS = 14  # accounts with no recent recommendation data


def resolve_visit_interval_days(account: Account, recommendation_key: str | None) -> int | None:
    """Single source of truth for "how often should this account be
    visited," shared by recommend_daily_assignments() below and
    generate_routes() (routing.py) so the two can't drift out of sync.

    Specification 3.2.2 -- a manager's pinned override always wins over
    the computed category, including over on_demand's normal "no standing
    schedule" rule: if a manager pins an interval, that's a deliberate
    decision to give the account a schedule anyway.
    """
    if account.override_interval_days is not None:
        return account.override_interval_days
    if recommendation_key == "on_demand":
        return None
    return VISIT_INTERVAL_DAYS.get(recommendation_key, DEFAULT_INTERVAL_DAYS)


def recommend_daily_assignments(
    db: Session, as_of: date | None = None, lookback_days: int = LOOKBACK_DAYS
) -> list[dict]:
    if lookback_days <= 0:
        raise ValueError("lookback_days must be positive")

    as_of = as_of or datetime.now(tz=timezone.utc).date()
    cutoff = as_of - timedelta(days=lookback_days)

    accounts = db.execute(select(Account)).scalars().all()
    results = []

    for account in accounts:
        recent_visits = [v for v in account.visits if v.visit_date >= cutoff]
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
        elif avg_sale >= TARGET_SALE_PER_STOP * 1.25:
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

        # Safe to derive from recent_visits alone (not the account's full
        # history): every visit up to `as_of` that's more recent than
        # `cutoff` is already included above, so the latest one in this
        # list is the true last visit date, not just the latest-in-window.
        last_visit_date = max(v.visit_date for v in recent_visits)
        # on_demand accounts have no standing schedule -- there is no
        # "next due" date to compute, by design -- unless a manager has
        # pinned an override interval anyway (see resolve_visit_interval_days).
        interval_days = resolve_visit_interval_days(account, recommendation)
        next_visit_due = None if interval_days is None else last_visit_date + timedelta(days=interval_days)

        results.append(
            {
                "account_id": account.id,
                "account_name": account.name,
                "city": account.city,
                "latitude": account.latitude,
                "longitude": account.longitude,
                "rep_name": account.rep.name,
                "avg_sale_per_stop": round(avg_sale, 2),
                "zero_sale_rate": round(zero_rate, 2),
                "avg_dwell_minutes": round(avg_dwell_minutes, 1) if avg_dwell_minutes is not None else None,
                "visits_in_window": len(recent_visits),
                "recommendation": recommendation,
                "reason": reason,
                "recommended_visit_interval_days": interval_days,
                "next_visit_due": next_visit_due.isoformat() if next_visit_due else None,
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
