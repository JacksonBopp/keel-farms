"""Prospect targeting: rank not-yet-customer accounts worth pursuing.

Addresses the sponsor's core stated problem: "there are 25k alcohol
accounts in Florida -- who do we sell to, and why?" Scoped to the
~50-mile radius they described.

This is NOT built on real prospect data. Florida's actual ~25,000-account
universe isn't available yet -- it's an open question for the sponsor
whether there's an existing source (e.g. the state's ABT license
database) or whether the team needs to build one. The seeded `Prospect`
records (app.db.seed) are synthetic placeholders so this scoring
mechanism can be built and demonstrated now, and pointed at real data
later without changing the approach.

Scoring signal, in plain terms: a prospect is more promising if there
are already several *high-performing* existing accounts of the same
type nearby (evidence this type of business does well in this area).
Distance to the nearest existing stop is also surfaced so a manager can
see how cheap the prospect would be to fold into an existing route.
"""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Account, Prospect
from app.services.distance import haversine_miles
from app.services.recommendation import TARGET_SALE_PER_STOP, recommend_daily_assignments

# Deliberately straight-line distance, not get_travel_distance_miles --
# this is a proximity *signal* ("is a similar high-performer nearby"),
# not route ordering, so exact road distance isn't worth an OSRM call
# per prospect x account pair.
NEARBY_RADIUS_MILES = 10
# Matches the recommendation engine's own "increase_frequency" threshold,
# so "high-performing" means the same thing in both places.
HIGH_PERFORMER_THRESHOLD = TARGET_SALE_PER_STOP * 1.25
STRONG_SIGNAL_COUNT = 2

TIER_ORDER = {"high_potential": 0, "some_potential": 1, "low_signal": 2}


def score_prospects(db: Session, as_of: date | None = None) -> list[dict]:
    recommendations = recommend_daily_assignments(db, as_of=as_of)
    # Accounts without a resolved address (real imported data pending
    # geocoding -- see import_mobisoft.py) have no coordinates to compare
    # against a prospect's location, so they're excluded from this
    # proximity signal entirely (they're still visible in every other
    # table/view).
    accounts_by_id = {
        a.id: a
        for a in db.execute(select(Account)).scalars().all()
        if a.latitude is not None and a.longitude is not None
    }

    high_performers = [
        accounts_by_id[r["account_id"]]
        for r in recommendations
        if r["avg_sale_per_stop"] >= HIGH_PERFORMER_THRESHOLD and r["account_id"] in accounts_by_id
    ]
    all_accounts = list(accounts_by_id.values())
    prospects = db.execute(select(Prospect)).scalars().all()

    results = []
    for prospect in prospects:
        nearby_high_performer_count = sum(
            1
            for a in high_performers
            if a.account_type == prospect.account_type
            and haversine_miles(prospect.latitude, prospect.longitude, a.latitude, a.longitude)
            <= NEARBY_RADIUS_MILES
        )

        nearest_existing_stop_miles = (
            round(
                min(
                    haversine_miles(prospect.latitude, prospect.longitude, a.latitude, a.longitude)
                    for a in all_accounts
                ),
                1,
            )
            if all_accounts
            else None
        )

        type_label = prospect.account_type.value.replace("_", " ")
        if nearby_high_performer_count >= STRONG_SIGNAL_COUNT:
            tier = "high_potential"
            reason = (
                f"{nearby_high_performer_count} nearby {type_label} accounts within "
                f"{NEARBY_RADIUS_MILES}mi are already averaging above "
                f"${HIGH_PERFORMER_THRESHOLD:.0f}/stop -- this type of business appears "
                "to do well in this area."
            )
        elif nearby_high_performer_count == 1:
            tier = "some_potential"
            reason = (
                f"1 nearby high-performing {type_label} account within "
                f"{NEARBY_RADIUS_MILES}mi -- limited but real signal."
            )
        else:
            tier = "low_signal"
            reason = (
                f"No high-performing {type_label} accounts found within "
                f"{NEARBY_RADIUS_MILES}mi -- no strong evidence yet either way."
            )

        results.append(
            {
                "prospect_id": prospect.id,
                "name": prospect.name,
                "account_type": prospect.account_type.value,
                "city": prospect.city,
                "latitude": prospect.latitude,
                "longitude": prospect.longitude,
                "nearby_high_performer_count": nearby_high_performer_count,
                "nearest_existing_stop_miles": nearest_existing_stop_miles,
                "tier": tier,
                "reason": reason,
            }
        )

    def sort_key(r: dict) -> tuple:
        dist = r["nearest_existing_stop_miles"]
        return (
            TIER_ORDER[r["tier"]],
            -r["nearby_high_performer_count"],
            dist if dist is not None else float("inf"),
        )

    results.sort(key=sort_key)
    return results
