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

TARGET_SALE_PER_STOP = 120.0
LOOKBACK_DAYS = 90
CHRONIC_ZERO_RATE = 0.4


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
        avg_dwell_minutes = sum(v.dwell_minutes for v in recent_visits) / len(recent_visits)

        recent_sorted = sorted(recent_visits, key=lambda v: v.visit_date)
        last_two = recent_sorted[-2:]
        chronic_zero = len(last_two) == 2 and all(v.sale_amount == 0 for v in last_two)

        if chronic_zero or zero_rate >= CHRONIC_ZERO_RATE:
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
                "avg_dwell_minutes": round(avg_dwell_minutes, 1),
                "visits_in_window": len(recent_visits),
                "recommendation": recommendation,
                "reason": reason,
            }
        )

    results.sort(key=lambda r: r["avg_sale_per_stop"], reverse=True)
    return results
