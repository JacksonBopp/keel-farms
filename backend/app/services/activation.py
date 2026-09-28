"""Brand ambassador event / sampling activation candidates.

This is one of the three core use cases named in the sponsor's original
scope (requirements.md: "Suggest brand ambassador events/sampling
activations based on delivery locations and sales performance.") --
alongside daily routing and account attention, both already built. This
was the one still missing.

v1 is deliberately narrow. The sponsor's own discovery notes tie a "good"
activation candidate to foot traffic, local events, and weather (see
docs/discovery-questions.md's Event/activation section) -- none of which
have a confirmed data source yet (see requirements.md's open discovery
questions). Rather than guess at that logic, this only uses internal data
already on hand: it groups existing accounts into geographic clusters
(same haversine-proximity approach as prospecting.py) and flags clusters
that are both dense and strong-performing as worth a closer look. That's
a real, explainable signal ("several engaged accounts already close
together here"), just not the full picture the sponsor described --
future work should fold in local-event/foot-traffic data once a source
is confirmed, not replace this.
"""

import math
from collections import Counter, defaultdict
from datetime import date

from sqlalchemy.orm import Session

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.services.recommendation import recommend_daily_assignments

# Roughly a comfortable single-location footprint for a sampling event or
# brand ambassador visit -- accounts within this distance of each other
# are treated as "the same area," not an attempt at precise geofencing.
GRID_CELL_MILES = 5.0
MIN_ACCOUNTS_PER_CLUSTER = 3
TOP_N_CANDIDATES = 5
MILES_PER_DEGREE_LAT = 69.0


def _grid_cell(lat: float, lon: float) -> tuple[int, int]:
    """Buckets a coordinate into a fixed-size (GRID_CELL_MILES) square
    grid, in miles from the home base -- not degrees, which would distort
    cell width east-west at this latitude. Good enough for "which accounts
    are roughly in the same area," not for precise geofencing.
    """
    miles_per_degree_lon = MILES_PER_DEGREE_LAT * math.cos(math.radians(HOME_BASE_LAT))
    x_miles = (lon - HOME_BASE_LON) * miles_per_degree_lon
    y_miles = (lat - HOME_BASE_LAT) * MILES_PER_DEGREE_LAT
    return (round(x_miles / GRID_CELL_MILES), round(y_miles / GRID_CELL_MILES))


def suggest_activation_candidates(
    db: Session, as_of: date | None = None, lookback_days: int = 90
) -> list[dict]:
    recommendations = recommend_daily_assignments(db, as_of=as_of, lookback_days=lookback_days)

    clusters: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for rec in recommendations:
        # Accounts without a resolved address (real imported data pending
        # geocoding -- see import_mobisoft.py) can't be placed in a
        # geographic cluster.
        if rec["latitude"] is None or rec["longitude"] is None:
            continue
        clusters[_grid_cell(rec["latitude"], rec["longitude"])].append(rec)

    candidates = []
    for accounts in clusters.values():
        if len(accounts) < MIN_ACCOUNTS_PER_CLUSTER:
            continue

        avg_sale = sum(a["avg_sale_per_stop"] for a in accounts) / len(accounts)
        increase_count = sum(1 for a in accounts if a["recommendation"] == "increase_frequency")
        # A label of convenience, not a geographic claim -- with the
        # current synthetic seed data (app.db.seed), an account's `city`
        # is assigned independently of its lat/lon, so two geographically
        # distinct clusters can legitimately share the same "Near X"
        # label. Real account data (a real street address) wouldn't have
        # this quirk. The actual cluster location is the lat/lon below.
        near_city = Counter(a["city"] for a in accounts).most_common(1)[0][0]

        reason = (
            f"{len(accounts)} active accounts within roughly {GRID_CELL_MILES:.0f} miles of "
            f"each other, averaging ${avg_sale:.0f}/stop"
        )
        if increase_count:
            reason += f", including {increase_count} flagged for increased visit frequency"
        reason += (
            " -- a cluster of engaged accounts like this is a reasonable place to consider a "
            "sampling event or brand ambassador visit. Based on account density and sales "
            "performance only; local foot traffic/event data isn't factored in yet."
        )

        candidates.append(
            {
                "area_label": f"Near {near_city}",
                "latitude": round(sum(a["latitude"] for a in accounts) / len(accounts), 5),
                "longitude": round(sum(a["longitude"] for a in accounts) / len(accounts), 5),
                "account_count": len(accounts),
                "avg_sale_per_stop": round(avg_sale, 2),
                "accounts_flagged_increase_frequency": increase_count,
                "reason": reason,
            }
        )

    # Both density and performance count -- a small cluster of very strong
    # accounts and a large cluster of merely-good ones can both be worth
    # surfacing, so rank by their product rather than either alone.
    candidates.sort(key=lambda c: c["avg_sale_per_stop"] * c["account_count"], reverse=True)
    return candidates[:TOP_N_CANDIDATES]
