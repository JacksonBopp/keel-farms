"""Per-rep performance, aggregated from visit history -- the sponsor's
"individual driver performance visibility" dashboard requirement. Existed
only piecemeal before this (a rep filter on the Accounts/Routes tabs);
this is the first place a manager can see one rep's numbers side by side
with another's.

Sales/upsell and route/pedal reps aren't directly comparable on
avg_sale_per_stop -- the sponsor described the upsell rep as making fewer,
higher-value stops (e.g. a Walmart endcap) while route/pedal reps deliver
more and sell less per stop. `role` is included specifically so a manager
doesn't misread a pedal rep's lower average as underperformance relative
to the upsell rep.
"""

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Rep
from app.services.policy import RECOMMENDATION_POLICY

LOOKBACK_DAYS = RECOMMENDATION_POLICY.rep_performance_lookback_days  # recommendation_policy.json


def rep_performance(db: Session, as_of: date | None = None, lookback_days: int = LOOKBACK_DAYS) -> list[dict]:
    if lookback_days <= 0:
        raise ValueError("lookback_days must be positive")

    as_of = as_of or datetime.now(tz=timezone.utc).date()
    cutoff = as_of - timedelta(days=lookback_days)

    reps = db.execute(select(Rep)).scalars().all()
    results = []

    for rep in reps:
        recent_visits = [v for v in rep.visits if v.visit_date >= cutoff]

        if not recent_visits:
            results.append(
                {
                    "rep_name": rep.name,
                    "role": rep.role.value if rep.role else None,
                    "visits_in_window": 0,
                    "accounts_visited": 0,
                    "avg_sale_per_stop": None,
                    "zero_sale_rate": None,
                    "avg_dwell_minutes": None,
                    "total_revenue": 0.0,
                    "new_pods_count": 0,
                }
            )
            continue

        sale_amounts = [v.sale_amount for v in recent_visits]
        avg_sale = sum(sale_amounts) / len(sale_amounts)
        zero_rate = sum(1 for s in sale_amounts if s == 0) / len(sale_amounts)
        known_dwells = [v.dwell_minutes for v in recent_visits if v.dwell_minutes is not None]
        avg_dwell = sum(known_dwells) / len(known_dwells) if known_dwells else None

        results.append(
            {
                "rep_name": rep.name,
                "role": rep.role.value if rep.role else None,
                "visits_in_window": len(recent_visits),
                "accounts_visited": len({v.account_id for v in recent_visits}),
                "avg_sale_per_stop": round(avg_sale, 2),
                "zero_sale_rate": round(zero_rate, 2),
                "avg_dwell_minutes": round(avg_dwell, 1) if avg_dwell is not None else None,
                "total_revenue": round(sum(sale_amounts), 2),
                # Specification 2.3.1 -- counted over the same lookback
                # window as the rest of this rep's numbers, not broken out
                # by week yet (that's a fast-follow, not built here).
                "new_pods_count": sum(1 for v in recent_visits if v.is_new_pod),
            }
        )

    # Reps with no visits in the window sort last regardless of the
    # nominal 0.0 total_revenue, rather than tying with a genuinely
    # zero-revenue-but-active rep.
    results.sort(key=lambda r: (r["avg_sale_per_stop"] is None, -(r["avg_sale_per_stop"] or 0)))
    return results
