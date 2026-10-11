"""Prospect targeting: rank not-yet-customer accounts worth pursuing.

Addresses the sponsor's core stated problem: "there are 25k alcohol
accounts in Florida -- who do we sell to, and why?" Scoped to the
~50-mile radius they described.

Real prospects come from Florida's public retail alcohol license file
(app.db.import_prospects): every licensed bar, restaurant, liquor store,
and grocery near Keel Farms that isn't already a customer. The demo seed
(app.db.seed) still uses synthetic prospects so the hosted demo never
shows real data.

Scoring signal, in plain terms: a prospect is more promising if there
are already several *strong* existing accounts of the same type nearby --
grade A or B in the sponsor's own model (evidence this type of business
does well in this area). Chains are handled separately: another store
of a chain Keel Farms is already in (a Publix that doesn't carry it yet)
is the strongest lead of all, while a chain Keel Farms isn't in yet is a
single pitch to that chain's buyer, not a store-by-store sale. Distance
to the nearest existing stop is also
surfaced so a manager can see how cheap the prospect would be to fold
into an existing route.
"""

import math
from collections import Counter, defaultdict
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.models import Account, AccountType, Prospect
from app.services.account_matching import CHAINS, chain_of
from app.services.distance import haversine_miles
from app.services.grading import grade_all_accounts

# Deliberately straight-line distance, not get_travel_distance_miles --
# this is a proximity *signal* ("is a similar strong account nearby"),
# not route ordering, so exact road distance isn't worth an OSRM call
# per prospect x account pair.
NEARBY_RADIUS_MILES = 10
STRONG_GRADES = {"A", "B"}
STRONG_SIGNAL_COUNT = 2

TIER_ORDER = {"high_potential": 0, "some_potential": 1, "low_signal": 2}

# Grid cell size for neighbor lookups. Thousands of real prospects times
# hundreds of accounts is too many pairwise distances per request, so
# accounts are bucketed by ~17-mile cells and only nearby cells searched.
_CELL_DEGREES = 0.25


def _cell(lat: float, lon: float) -> tuple[int, int]:
    return (math.floor(lat / _CELL_DEGREES), math.floor(lon / _CELL_DEGREES))


_MILES_PER_DEGREE_LAT = 69.0
_LON_SCALE = math.cos(math.radians(HOME_BASE_LAT))  # fine within a ~100mi region


class _AccountGrid:
    """Accounts as plain (lat, lon, type, name, rep) tuples bucketed by cell --
    reading ORM attributes inside a thousands-by-hundreds loop is most of
    the cost."""

    def __init__(self, accounts: list[Account]):
        self.points = [(a.latitude, a.longitude, a.account_type, a.name, a.rep.name) for a in accounts]
        self.cells: dict[tuple[int, int], list[tuple]] = defaultdict(list)
        for point in self.points:
            self.cells[_cell(point[0], point[1])].append(point)

    def near(self, lat: float, lon: float) -> list[tuple]:
        row, col = _cell(lat, lon)
        return [p for dr in (-1, 0, 1) for dc in (-1, 0, 1) for p in self.cells.get((row + dr, col + dc), [])]

    def nearest(self, lat: float, lon: float) -> tuple[float, tuple] | None:
        """(miles, account point) for the closest account."""
        if not self.points:
            return None

        def closest(points):
            return min(points, key=lambda p: (p[0] - lat) ** 2 + ((p[1] - lon) * _LON_SCALE) ** 2)

        # Anything in the 3x3 block within one cell's width (~15mi) is
        # guaranteed nearest; otherwise fall back to scanning everything.
        local = self.near(lat, lon)
        if local:
            best = closest(local)
            miles = haversine_miles(lat, lon, best[0], best[1])
            if miles <= _CELL_DEGREES * _MILES_PER_DEGREE_LAT * _LON_SCALE:
                return miles, best
        best = closest(self.points)
        return haversine_miles(lat, lon, best[0], best[1]), best


# Close enough that a rep already driving to the nearby account can drop in.
HANDOFF_RADIUS_MILES = 1.5

_WHO_TO_ASK = {
    AccountType.RESTAURANT: "the bar manager or beverage director",
    AccountType.BAR: "the bar manager",
    AccountType.LIQUOR_STORE: "the owner or wine and beer buyer",
    AccountType.GROCERY: "the store manager or beer and wine manager",
    AccountType.OTHER: "whoever buys their wine and beer",
}


def next_step(
    account_type: AccountType,
    chain: str | None,
    chain_store_count: int,
    nearest_miles: float | None,
    nearest_point: tuple | None,
) -> str:
    """One concrete thing to do about this prospect, in plain words."""
    who = _WHO_TO_ASK.get(account_type, _WHO_TO_ASK[AccountType.OTHER])
    if chain and chain_store_count < STRONG_SIGNAL_COUNT:
        return (
            f"Contact {CHAINS[chain]}'s regional or corporate buyer -- individual stores "
            "usually can't add a new vendor on their own."
        )
    handoff = ""
    if nearest_point is not None and nearest_miles is not None and nearest_miles <= HANDOFF_RADIUS_MILES:
        _, _, _, account_name, rep_name = nearest_point
        handoff = (
            f"{rep_name} already stops at {account_name}, {nearest_miles:.1f} mi away -- "
            "drop in with samples on that visit. "
        )
    if chain:
        return (
            f"{handoff}Ask for {who} and mention the {chain_store_count} other {CHAINS[chain]} "
            "stores that already carry Keel Farms."
        )
    if handoff:
        return f"{handoff}Ask for {who}."
    return f"Call first and ask for {who} -- there's no current stop close by to fold a visit into."


def score_prospects(db: Session, as_of: date | None = None) -> list[dict]:
    as_of = as_of or datetime.now(tz=timezone.utc).date()
    grades = grade_all_accounts(db, as_of)
    # Accounts without a resolved address have no coordinates to compare
    # against a prospect's location, so they're left out of this proximity
    # signal (they're still visible in every other table/view).
    accounts = [
        a for a in db.execute(select(Account)).scalars().all() if a.latitude is not None and a.longitude is not None
    ]
    all_grid = _AccountGrid(accounts)
    # Independent accounts only: a Publix doing well says nothing about
    # whether the corner market down the street would.
    strong_grid = _AccountGrid(
        [a for a in accounts if grades[a.id].grade in STRONG_GRADES and chain_of(a.name) is None]
    )
    prospects = db.execute(select(Prospect)).scalars().all()
    stores_by_chain = Counter(chain_of(a.name) for a in accounts)

    results = []
    for prospect in prospects:
        nearby_high_performer_count = sum(
            1
            for lat, lon, account_type, _, _ in strong_grid.near(prospect.latitude, prospect.longitude)
            if account_type == prospect.account_type
            and haversine_miles(prospect.latitude, prospect.longitude, lat, lon) <= NEARBY_RADIUS_MILES
        )
        found = all_grid.nearest(prospect.latitude, prospect.longitude)
        nearest, nearest_point = found if found else (None, None)

        type_label = prospect.account_type.value.replace("_", " ")
        chain = chain_of(prospect.name)
        if chain and stores_by_chain[chain] >= STRONG_SIGNAL_COUNT:
            tier = "high_potential"
            reason = (
                f"Keel Farms is already in {stores_by_chain[chain]} other {CHAINS[chain]} stores -- "
                "this one doesn't carry it yet."
            )
        elif chain:
            tier = "low_signal"
            reason = (
                f"{CHAINS[chain]} decides what it stocks at the corporate level -- "
                "one pitch to their buyer, not a store-by-store sale."
            )
        elif nearby_high_performer_count >= STRONG_SIGNAL_COUNT:
            tier = "high_potential"
            reason = (
                f"{nearby_high_performer_count} {type_label} accounts within "
                f"{NEARBY_RADIUS_MILES}mi are already grade A or B -- this type of business "
                "does well for Keel Farms in this area."
            )
        elif nearby_high_performer_count == 1:
            tier = "some_potential"
            reason = (
                f"1 {type_label} account within {NEARBY_RADIUS_MILES}mi is already "
                "grade A or B -- limited but real signal."
            )
        else:
            tier = "low_signal"
            reason = (
                f"No grade A or B {type_label} accounts within "
                f"{NEARBY_RADIUS_MILES}mi -- no strong evidence yet either way."
            )

        results.append(
            {
                "prospect_id": prospect.id,
                "name": prospect.name,
                "account_type": prospect.account_type.value,
                "city": prospect.city,
                "street_address": prospect.street_address,
                "license_series": prospect.license_series,
                "chain": CHAINS[chain] if chain else None,
                "latitude": prospect.latitude,
                "longitude": prospect.longitude,
                "miles_from_home": round(
                    haversine_miles(HOME_BASE_LAT, HOME_BASE_LON, prospect.latitude, prospect.longitude), 1
                ),
                "nearby_high_performer_count": nearby_high_performer_count,
                "nearest_existing_stop_miles": round(nearest, 1) if nearest is not None else None,
                "tier": tier,
                "reason": reason,
                "next_step": next_step(prospect.account_type, chain, stores_by_chain[chain] if chain else 0, nearest, nearest_point),
            }
        )

    def sort_key(r: dict) -> tuple:
        dist = r["nearest_existing_stop_miles"]
        return (
            TIER_ORDER[r["tier"]],
            # Within a tier, another store of a chain Keel Farms is already in first.
            0 if r["chain"] and r["tier"] == "high_potential" else 1,
            -r["nearby_high_performer_count"],
            dist if dist is not None else float("inf"),
        )

    results.sort(key=sort_key)
    return results
