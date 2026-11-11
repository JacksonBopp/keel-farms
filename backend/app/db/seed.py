"""Generate synthetic sample data shaped like Keel Farms' real business.

This is NOT real Keel Farms data -- it's randomly generated to match the
scale and patterns described by the sponsor (170 delivery accounts within
~50 miles of Plant City FL, 3 field reps with different roles, seasonality
tied to snowbird season and the Strawberry Festival) so the team can build
and test the recommendation engine and dashboard without touching real
customer/financial data.

Run with: python -m app.db.seed
"""

import math
import random
from collections import Counter
from datetime import date, timedelta

from sqlalchemy.orm import Session

from app.db import migrations
from app.db.base import Base, engine
from app.db.models import Account, AccountType, LocationSource, Prospect, Rep, RepRole, Visit

random.seed(42)

# Synthetic accounts and prospects are placed in the towns below -- sample
# data, not a business rule (the prospect and service radii are in
# routing_policy.json).

CITIES_BY_DISTANCE = [
    ("Plant City", 0),
    ("Dover", 6),
    ("Seffner", 10),
    ("Valrico", 12),
    ("Brandon", 15),
    ("Lakeland", 20),
    ("Riverview", 18),
    ("Winter Haven", 28),
    ("Auburndale", 24),
    ("Mulberry", 22),
    ("Zephyrhills", 25),
    ("Sun City Center", 30),
    ("Wesley Chapel", 32),
    ("Tampa", 24),
    ("Bartow", 33),
]

# Each town's centre (public map coordinates, rounded) and main ZIP code, so
# a synthetic account's pin sits in the town it's labelled with.
CITY_CENTERS = {
    "Plant City": (28.0186, -82.1129, "33563"),
    "Dover": (27.9947, -82.2198, "33527"),
    "Seffner": (27.9836, -82.2759, "33584"),
    "Valrico": (27.9370, -82.2365, "33594"),
    "Brandon": (27.9378, -82.2859, "33511"),
    "Lakeland": (28.0395, -81.9498, "33801"),
    "Riverview": (27.8661, -82.3265, "33569"),
    "Winter Haven": (28.0222, -81.7329, "33880"),
    "Auburndale": (28.0653, -81.7887, "33823"),
    "Mulberry": (27.8953, -81.9734, "33860"),
    "Zephyrhills": (28.2336, -82.1812, "33542"),
    "Sun City Center": (27.7181, -82.3518, "33573"),
    "Wesley Chapel": (28.2397, -82.3279, "33544"),
    "Tampa": (27.9506, -82.4572, "33602"),
    "Bartow": (27.8964, -81.8431, "33830"),
}
# Pins land within this distance of their town's centre.
TOWN_SPREAD_MILES = 2.5
# Made-up street addresses -- generic names, not looked up anywhere.
STREET_NAMES = ["Oak", "Pine", "Maple", "Cedar", "Palm", "Lake", "Park", "Orange", "Citrus", "Magnolia", "Cypress", "Main"]
STREET_SUFFIXES = ["St", "Ave", "Rd", "Blvd", "Dr"]
# A few accounts whose address couldn't be placed on the map, as happens with
# real imports: the demo shows them as "No location" (S-1.8), ready to fix.
UNPLACED_ACCOUNTS = {8, 43, 100, 152}  # account numbers (#n in the name)

NAME_TEMPLATES = {
    AccountType.LIQUOR_STORE: ["{city} Wine & Spirits", "{city} Beverage Co.", "{city} Package Store", "The Bottle Shop of {city}"],
    AccountType.RESTAURANT: ["{city} Family Restaurant", "{city} Grill", "The {city} Table", "{city} Bistro"],
    AccountType.GROCERY: ["{city} Market", "{city} Corner Grocery", "{city} Fresh Market"],
    AccountType.BAR: ["{city} Tap House", "{city} Pub", "The {city} Tavern"],
}

# AccountType.OTHER is a real-import-only bucket (see its docstring in
# models.py) for accounts that don't cleanly match a keyword rule --
# there's no name template or plausible weight for it here, so the
# synthetic generator below never produces one.
SYNTHETIC_ACCOUNT_TYPES = list(NAME_TEMPLATES.keys())
SYNTHETIC_ACCOUNT_TYPE_WEIGHTS = [0.35, 0.3, 0.2, 0.15]

REPS = [
    {"name": "Sales Rep 1 (Upsell)", "role": RepRole.SALES_UPSELL, "hire_date": date(2023, 3, 15)},
    {"name": "Route Rep 1 (Pedal)", "role": RepRole.ROUTE_PEDAL, "hire_date": date(2021, 6, 1)},
    {"name": "Route Rep 2 (Pedal)", "role": RepRole.ROUTE_PEDAL, "hire_date": date(2025, 1, 10)},
]

TOTAL_ACCOUNTS = 170
TOTAL_PROSPECTS = 150
WEEKS_OF_HISTORY = 16
# Fixed rather than datetime.now() so re-seeding produces the same dataset
# every time (reproducible for the whole team, not date-dependent).
TODAY = date(2026, 9, 3)


def random_point_within_radius(center_lat: float, center_lon: float, max_miles: float) -> tuple[float, float]:
    distance = math.sqrt(random.random()) * max_miles
    angle = random.uniform(0, 2 * math.pi)
    miles_per_degree_lat = 69.0
    miles_per_degree_lon = 69.0 * math.cos(math.radians(center_lat))
    lat = center_lat + (distance * math.sin(angle)) / miles_per_degree_lat
    lon = center_lon + (distance * math.cos(angle)) / miles_per_degree_lon
    return lat, lon


def seasonality_multiplier(visit_date: date, near_plant_city: bool) -> float:
    month = visit_date.month
    multiplier = 1.0
    if month in (11, 12, 1, 2, 3, 4):
        multiplier *= 1.3  # snowbird season
    if month == 7:
        multiplier *= 0.85  # summer slowdown
    if near_plant_city and month in (2, 3) and visit_date.day <= 15:
        multiplier *= 1.4  # Strawberry Festival bump
    return multiplier


CITY_NAMES = [c for c, _ in CITIES_BY_DISTANCE]
# Nearby cities are more likely, mirroring a real book of business clustered
# around the home base rather than spread evenly across the whole radius.
CITY_WEIGHTS = [1.0 / (distance + 5) for _, distance in CITIES_BY_DISTANCE]


def point_in_town(city: str) -> tuple[float, float]:
    lat, lon, _ = CITY_CENTERS[city]
    return random_point_within_radius(lat, lon, TOWN_SPREAD_MILES)


def street_address() -> str:
    return f"{random.randint(100, 9999)} {random.choice(STREET_NAMES)} {random.choice(STREET_SUFFIXES)}"


def make_accounts() -> list[Account]:
    accounts = []
    account_types = SYNTHETIC_ACCOUNT_TYPES
    for i in range(TOTAL_ACCOUNTS):
        city = random.choices(CITY_NAMES, weights=CITY_WEIGHTS, k=1)[0]
        lat, lon = point_in_town(city)
        account_type = random.choices(
            account_types, weights=SYNTHETIC_ACCOUNT_TYPE_WEIGHTS, k=1
        )[0]
        template = random.choice(NAME_TEMPLATES[account_type])
        name = template.format(city=city) + f" #{i + 1}"
        placed = i + 1 not in UNPLACED_ACCOUNTS
        accounts.append(
            Account(
                name=name,
                account_type=account_type,
                city=city,
                street_address=street_address(),
                zip_code=CITY_CENTERS[city][2],
                latitude=lat if placed else None,
                longitude=lon if placed else None,
                location_source=LocationSource.GEOCODED if placed else None,
            )
        )
    return accounts


def make_prospects() -> list[Prospect]:
    """Not-yet-customer accounts, scattered the same way as real accounts.

    This is a placeholder for Florida's real ~25,000-account universe
    (scaled way down and synthetic) so the prospect-scoring mechanism in
    app.services.prospecting can be built and demoed before the sponsor
    confirms a real data source (e.g. the state ABT license database).
    """
    prospects = []
    account_types = SYNTHETIC_ACCOUNT_TYPES
    for i in range(TOTAL_PROSPECTS):
        city = random.choices(CITY_NAMES, weights=CITY_WEIGHTS, k=1)[0]
        lat, lon = point_in_town(city)
        account_type = random.choices(account_types, weights=SYNTHETIC_ACCOUNT_TYPE_WEIGHTS, k=1)[0]
        template = random.choice(NAME_TEMPLATES[account_type])
        name = template.format(city=city) + f" (Prospect #{i + 1})"
        prospects.append(
            Prospect(name=name, account_type=account_type, city=city, latitude=lat, longitude=lon)
        )
    return prospects


def assign_reps(accounts: list[Account], reps: list[Rep]) -> None:
    sales_rep = next(r for r in reps if r.role == RepRole.SALES_UPSELL)
    route_reps = [r for r in reps if r.role == RepRole.ROUTE_PEDAL]

    # Sales/upsell rep gets a smaller set of higher-value account types.
    priority_types = {AccountType.LIQUOR_STORE, AccountType.RESTAURANT}
    candidates = [a for a in accounts if a.account_type in priority_types]
    sales_accounts = random.sample(candidates, k=min(30, len(candidates)))
    for a in sales_accounts:
        a.rep = sales_rep

    remaining = [a for a in accounts if a.rep is None]
    random.shuffle(remaining)
    for i, a in enumerate(remaining):
        a.rep = route_reps[i % len(route_reps)]


def performance_tier(account: Account) -> dict:
    # Chronic-zero and mid/high performers mixed in so the recommendation
    # engine has real signal to detect, matching the sponsor's stated
    # problem ("too many stops where they sell zero").
    roll = random.random()
    if roll < 0.15:
        return {"mean": 35, "zero_rate": 0.5}
    if roll < 0.55:
        return {"mean": 110, "zero_rate": 0.2}
    return {"mean": 190, "zero_rate": 0.05}


def make_visits(accounts: list[Account]) -> list[Visit]:
    visits = []
    start = TODAY - timedelta(weeks=WEEKS_OF_HISTORY)
    first_monday = start - timedelta(days=start.weekday())
    accounts_seen_by_rep: Counter[str] = Counter()

    for account in accounts:
        tier = performance_tier(account)
        near_plant_city = account.city == "Plant City"
        is_sales_rep = account.rep.role == RepRole.SALES_UPSELL
        # Route/pedal accounts get visited more often (deliver more, sell
        # less per stop); sales/upsell accounts less often but bigger.
        visit_interval_weeks = 1 if not is_sales_rep else 2

        # Each rep works Monday-Friday, so their accounts are spread over
        # the week (and a bi-weekly rep's over alternating weeks). Starting
        # every account on the same date put all check-ins on one weekday,
        # which made each rep look like they work one very long day a week.
        position = accounts_seen_by_rep[account.rep.name]
        accounts_seen_by_rep[account.rep.name] += 1
        visit_date = first_monday + timedelta(days=position % 5, weeks=(position // 5) % visit_interval_weeks)
        while visit_date <= TODAY:
            zero_sale = random.random() < tier["zero_rate"]
            multiplier = seasonality_multiplier(visit_date, near_plant_city)
            if zero_sale:
                sale_amount = 0.0
                dwell = random.randint(5, 15)
            else:
                noise = random.gauss(1.0, 0.25)
                sale_amount = max(0.0, tier["mean"] * multiplier * noise)
                dwell = random.randint(15, 45) + (15 if is_sales_rep else 0)

            visits.append(
                Visit(
                    account=account,
                    rep=account.rep,
                    visit_date=visit_date,
                    sale_amount=round(sale_amount, 2),
                    dwell_minutes=dwell,
                )
            )
            visit_date += timedelta(weeks=visit_interval_weeks)

    return visits


def seed() -> None:
    """Rebuild every table and load the synthetic data in one transaction.

    The hosted demo runs this on every deploy while the previous server is
    still answering requests. PostgreSQL drops and creates tables inside a
    transaction, so that server sees the complete old data until the commit
    and the complete new data after it -- never empty tables -- and a seed
    that fails partway leaves the old data in place.
    """
    with engine.begin() as connection:
        Base.metadata.drop_all(bind=connection)
        Base.metadata.create_all(bind=connection)
        # Built from the models, so it is already at the latest migration.
        migrations.stamp(connection)

        db = Session(bind=connection, autoflush=False)
        reps = [Rep(name=r["name"], role=r["role"], hire_date=r["hire_date"]) for r in REPS]
        db.add_all(reps)
        db.flush()

        accounts = make_accounts()
        db.add_all(accounts)
        assign_reps(accounts, reps)
        db.flush()

        visits = make_visits(accounts)
        db.add_all(visits)

        prospects = make_prospects()
        db.add_all(prospects)
        db.flush()
        db.close()
    print(
        f"Seeded {len(reps)} reps, {len(accounts)} accounts, {len(visits)} visits, "
        f"{len(prospects)} prospects."
    )


if __name__ == "__main__":
    seed()
