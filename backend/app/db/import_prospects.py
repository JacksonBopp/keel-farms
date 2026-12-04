"""Load real prospects from Florida's public alcohol license file.

The Division of Alcoholic Beverages and Tobacco publishes every retail
alcohol license in the state as a free CSV, refreshed daily:
https://www2.myfloridalicense.com/alcoholic-beverages-and-tobacco/public-records/
(file bd4006lic.csv). That is the "25k alcohol accounts in Florida" the
sponsor asked about -- every business that can legally stock Keel Farms.

Pipeline:

1. Active licenses (status 20) of the types Keel Farms can sell into:
   beer & wine package (2APS), beer & wine on-premises (2COP), liquor
   package stores (3PS...), and full-liquor bars/restaurants (4COP).
2. Drop convenience stores, gas stations, pharmacies, and dollar stores --
   licensed, but not where a farm winery's product sells.
3. Drop businesses that are already customers: same street address and
   ZIP as a Mobisoft account or QuickBooks customer, or a matching name in
   the same ZIP. Keel Farms' own license is dropped too.
4. Pre-filter by ZIP code centroid (Census ZCTA file) so only addresses
   anywhere near the radius get geocoded, then geocode each address with
   the Census batch geocoder. A centroid is never used as a pin.
5. Keep prospects within 50 miles of Keel Farms, plus ones out to the
   80-mile service radius that sit within 5 miles of an existing A/B
   account -- a rep already drives past them. (All three distances are
   set in routing_policy.json.)

Re-runnable: geocoding results are cached under data/raw/prospects/, and
the prospects this importer loaded (those with no data source) are replaced
on each run. Prospects a dashboard data source stored
(app/services/data_sources.py) are left alone, and a license one of them
already holds is not stored again.

Run: python -m app.db.import_prospects
"""

import csv
import io
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

import httpx
from sqlalchemy import delete, select

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.base import SessionLocal
from app.db.import_mobisoft import QUICKBOOKS_CUSTOMERS_XLS, load_quickbooks_customers
from app.db.models import Account, AccountType, DataSource, DataSourceKind, Prospect
from app.services.account_matching import chain_of, chain_store, match_key, store_key
from app.services.distance import haversine_miles
from app.services.grading import grade_all_accounts
from app.services.policy import ROUTING_POLICY

DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "raw" / "prospects"
LICENSE_CSV = DATA_DIR / "bd4006lic.csv"
ZCTA_TXT = DATA_DIR / "2024_Gaz_zcta_national.txt"
GEOCODE_CACHE_CSV = DATA_DIR / "geocoded.csv"
REVIEW_CSV_OUT = DATA_DIR / "prospect_import_review.csv"

CENSUS_BATCH_URL = "https://geocoding.geo.census.gov/geocoder/locations/addressbatch"
CENSUS_BATCH_SIZE = 1000

# All three are set in routing_policy.json (S-N6.3).
PROSPECT_RADIUS_MILES = ROUTING_POLICY.prospect_radius_miles
SERVICE_RADIUS_MILES = ROUTING_POLICY.service_radius_miles
NEAR_ROUTE_MILES = ROUTING_POLICY.near_route_miles
# A prospect this close to an existing account with the same first word in
# its name is that account under a different spelling ("Harbor Liquor" vs
# "Harbor Liquors Brandon"), not a new business next door.
SAME_SPOT_MILES = 0.1
# Slack on the ZIP-centroid pre-filter: a big rural ZIP's centroid can sit
# several miles from addresses inside it.
ZIP_PREFILTER_SLACK_MILES = 8.0

ACTIVE_STATUS = "20"
NAME_MATCH_THRESHOLD = 0.85

# Package licenses that are licensed to sell alcohol, but aren't a fit for
# a farm winery/cidery: convenience stores, gas stations, pharmacies...
LOW_FIT_PACKAGE_RE = re.compile(
    r"7-?\s?eleven|\b7 ?11\b|circle k|\bwawa\b|racetrac|race trac|speedway|sunoco|\bshell\b|"
    r"\bmobil\b|exxon|chevron|citgo|marathon|\bbp\b|valero|thorntons|kangaroo|murphy usa|"
    r"\brebel\b|gopuff|walgreen|\bcvs\b|dollar general|family dollar|dollar tree|\bkwik\b|"
    r"quick ?stop|food ?mart|\bmini ?mart|\bgas\b|\bfuel\b|smoke|vape|tobacco|bodega",
    re.IGNORECASE,
)
LOW_FIT_ON_PREMISES_RE = re.compile(r"smoke shop|hookah|vape", re.IGNORECASE)
LIQUOR_RE = re.compile(
    r"liquor|spirits|package|\bwine\b|wines|bottle|beverage|total wine|\babc\b|beer ?(?:store|depot|barn)", re.IGNORECASE
)
# On-premises licenses that are really shops with a tasting counter.
WINE_SHOP_RE = re.compile(r"liquor|package|wine (?:shop|company|co\b|cellar|library|store|vault)|\bwines\b", re.IGNORECASE)
BAR_RE = re.compile(
    r"\bbar\b|\bpub\b|tavern|lounge|saloon|taproom|tap ?house|\btap\b|brew|cantina|cocktail|"
    r"billiard|night ?club|speakeasy|ale ?house|beer garden|biergarten|winery|cidery|meadery",
    re.IGNORECASE,
)
VENUE_RE = re.compile(r"hotel|resort|\binn\b|suites|marriott|hilton|hyatt|club|golf|country|stadium|arena", re.IGNORECASE)
RESTAURANT_RE = re.compile(
    r"restaurant|grill|bistro|eatery|cafe|kitchen|pizz|diner|steak|sushi|taco|bbq|bar-b-q|"
    r"seafood|oyster|trattoria|ristorante|cuisine|chophouse|burger|wings|thai|mexican|italian",
    re.IGNORECASE,
)
GROCERY_RE = re.compile(
    r"publix|winn.?dixie|wal.?mart|\baldi\b|sprouts|whole foods|trader joe|target|costco|"
    r"sam'?s club|bj'?s|save.?a.?lot|fresh market|market|mercado|grocer|supermarket|supercenter|"
    r"\bfoods?\b|food store|fresco|sedano|presidente|bravo|fiesta",
    re.IGNORECASE,
)

_STREET_NUMBER_RE = re.compile(r"^\s*(\d+)[-\w]*\s+(.*)$")
_DIRECTIONS = {"n", "s", "e", "w", "ne", "nw", "se", "sw", "north", "south", "east", "west"}


@dataclass
class License:
    number: str
    series: str
    modifier: str
    name: str
    street: str
    city: str
    zip_code: str


def display_name(raw: str) -> str:
    """'BEEF O'BRADY'S #123' -> "Beef O'Brady's #123"."""
    titled = raw.strip().title()
    return re.sub(r"'S\b", "'s", titled)


def address_key(street: str, zip_code: str) -> str | None:
    """'8120 Bayview Road W, Ste 3' + '34210-1234' -> '8120 bayview|342'.
    House number plus the first real street word is enough to tell two
    businesses apart without tripping over Road/Rd, suites, or N/S/E/W.
    Only the ZIP's first three digits count: QuickBooks often holds a
    mailing ZIP (33601) where the license has the store's own (33629)."""
    match = _STREET_NUMBER_RE.match((street or "").split(",")[0].lower())
    zip3 = (zip_code or "")[:3]
    if not match or len(zip3) < 3:
        return None
    words = [w for w in re.findall(r"[a-z0-9]+", match.group(2)) if w not in _DIRECTIONS]
    if not words:
        return None
    return f"{match.group(1)} {words[0]}|{zip3}"


def first_word(name: str) -> str:
    key = match_key(name)
    return key.split()[0] if key else ""


def within_reach(coords: tuple[float, float], strong_accounts: list[tuple[float, float]]) -> bool:
    """Whether a prospect at `coords` is kept: within PROSPECT_RADIUS_MILES
    of Keel Farms, or out to SERVICE_RADIUS_MILES and within
    NEAR_ROUTE_MILES of an A or B account (`strong_accounts`, as
    coordinates) -- a rep already drives past it."""
    miles = haversine_miles(HOME_BASE_LAT, HOME_BASE_LON, *coords)
    if miles <= PROSPECT_RADIUS_MILES:
        return True
    return miles <= SERVICE_RADIUS_MILES and any(
        haversine_miles(*coords, lat, lon) <= NEAR_ROUTE_MILES for lat, lon in strong_accounts
    )


def licenses_held_by_data_sources(db) -> set[str]:
    """License numbers of prospects a dashboard data source stored -- left in
    place by this importer, so not stored again (DR-8). A Florida-ABT refresh
    keeps the license number as license_number and external_ref; older
    refreshes kept only external_ref."""
    numbers = db.execute(
        select(Prospect.license_number).where(Prospect.source_id.is_not(None), Prospect.license_number.is_not(None))
    ).scalars()
    refs = db.execute(
        select(Prospect.external_ref)
        .join(DataSource, Prospect.source_id == DataSource.id)
        .where(DataSource.kind == DataSourceKind.FLORIDA_ABT, Prospect.external_ref.is_not(None))
    ).scalars()
    return set(numbers) | set(refs)


def same_spot_account(name: str, coords: tuple[float, float], placed_independents: list[tuple]) -> str | None:
    """The existing independent account this prospect really is, if any:
    practically the same location and the same first word in the name.
    Chains are skipped -- they're matched by store number, and a chain's
    liquor store next to its supermarket is a separate store."""
    if chain_of(name) is not None:
        return None
    word = first_word(name)
    for lat, lon, account_word, account_name in placed_independents:
        if account_word == word and haversine_miles(*coords, lat, lon) <= SAME_SPOT_MILES:
            return account_name
    return None


def classify(lic: License) -> AccountType | None:
    """None = a low-fit business to leave out entirely."""
    name = lic.name
    if lic.series.endswith("PS"):  # package (take-home) licenses
        if LOW_FIT_PACKAGE_RE.search(name):
            return None
        if lic.series.startswith("3") or LIQUOR_RE.search(name):
            return AccountType.LIQUOR_STORE
        return AccountType.GROCERY if GROCERY_RE.search(name) else AccountType.OTHER

    # On-premises (COP) licenses.
    if LOW_FIT_ON_PREMISES_RE.search(name):
        return None
    if WINE_SHOP_RE.search(name) and "bar" not in name.lower():
        return AccountType.LIQUOR_STORE
    if BAR_RE.search(name):
        return AccountType.BAR
    if lic.modifier.startswith("SF") or RESTAURANT_RE.search(name) or lic.series == "2COP":
        return AccountType.RESTAURANT
    if VENUE_RE.search(name):
        return AccountType.OTHER
    return AccountType.BAR  # quota (4COP) license with no food-service modifier


def load_licenses(path: Path) -> tuple[list[License], int]:
    """The active licenses of relevant types, and how many rows were left
    out (inactive, another license type, or no name or street)."""
    licenses = []
    left_out = 0
    with open(path, encoding="latin-1", newline="") as f:
        for row in csv.DictReader(f):
            series = row["Series"].strip()
            if row["Primary Status"].strip() != ACTIVE_STATUS or series[:1] not in {"2", "3", "4"}:
                left_out += 1
                continue
            street = ", ".join(
                part.strip() for part in (row["Location Address 1"], row["Location Address 2"]) if part.strip()
            )
            name = row["DBA"].strip() or row["Owner Name"].strip()
            if not name or not street:
                left_out += 1
                continue
            licenses.append(
                License(
                    number=row["License Number"].strip(),
                    series=series,
                    modifier=row["Modifier"].strip(),
                    name=name,
                    street=street,
                    city=row["Location City"].strip(),
                    zip_code=row["Location ZIP"].strip()[:5],
                )
            )
    return licenses, left_out


def load_zip_centroids(path: Path) -> dict[str, tuple[float, float]]:
    centroids = {}
    with open(path, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            row = {k.strip(): v.strip() for k, v in row.items()}
            centroids[row["GEOID"]] = (float(row["INTPTLAT"]), float(row["INTPTLONG"]))
    return centroids


class CustomerIndex:
    """Existing customers (Mobisoft accounts + QuickBooks customers): by
    chain + store number anywhere, by street address, and by name within
    the same ZIP code or city."""

    def __init__(self, entries: list[tuple[str, str, str, str]]):
        self.addresses: set[str] = set()
        self.chain_stores: set[tuple[str, str]] = set()
        self.names_by_place: dict[str, list[str]] = {}
        for name, street, city, zip_code in entries:
            key = address_key(street, zip_code)
            if key:
                self.addresses.add(key)
            store = chain_store(name)
            if store:
                self.chain_stores.add(store)
            for place in {zip_code[:5], city.strip().lower()} - {""}:
                self.names_by_place.setdefault(place, []).append(name)

    def is_customer(self, lic: License) -> bool:
        if chain_store(lic.name) in self.chain_stores:
            return True
        if address_key(lic.street, lic.zip_code) in self.addresses:
            return True
        key, skey = match_key(lic.name), store_key(lic.name)
        nearby = self.names_by_place.get(lic.zip_code, []) + self.names_by_place.get(lic.city.strip().lower(), [])
        for name in nearby:
            if skey and skey == store_key(name):
                return True
            if SequenceMatcher(None, key, match_key(name)).ratio() >= NAME_MATCH_THRESHOLD:
                return True
        return False


class BatchGeocodeCache:
    """Census batch geocoder results, remembered by license number + address
    so a re-run (or tomorrow's refreshed license file) only geocodes what's
    new. Misses are cached too; network failures are not."""

    def __init__(self, path: Path):
        self.path = path
        self._cache: dict[str, tuple[float, float] | None] = {}
        if path.exists():
            with open(path, encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    self._cache[row["key"]] = (float(row["lat"]), float(row["lon"])) if row["lat"] else None

    @staticmethod
    def key(lic: License) -> str:
        return f"{lic.number}|{lic.street}|{lic.zip_code}"

    def get(self, lic: License) -> tuple[float, float] | None:
        return self._cache.get(self.key(lic))

    def missing(self, licenses: list[License]) -> list[License]:
        return [lic for lic in licenses if self.key(lic) not in self._cache]

    def geocode_all(self, licenses: list[License], client: httpx.Client) -> None:
        todo = self.missing(licenses)
        for start in range(0, len(todo), CENSUS_BATCH_SIZE):
            chunk = todo[start : start + CENSUS_BATCH_SIZE]
            print(f"  geocoding {start + 1}-{start + len(chunk)} of {len(todo)}...", flush=True)
            try:
                results = census_batch(chunk, client)
            except httpx.HTTPError as exc:
                print(f"  batch failed ({exc}); will retry on the next run")
                continue
            for i, lic in enumerate(chunk):
                self._cache[self.key(lic)] = results.get(str(i))
            self.save()

    def save(self) -> None:
        with open(self.path, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["key", "lat", "lon"])
            for key, coords in sorted(self._cache.items()):
                writer.writerow([key, *(coords if coords else ("", ""))])


def census_batch(licenses: list[License], client: httpx.Client) -> dict[str, tuple[float, float]]:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    for i, lic in enumerate(licenses):
        writer.writerow([i, lic.street.split(",")[0], lic.city, "FL", lic.zip_code])
    resp = client.post(
        CENSUS_BATCH_URL,
        data={"benchmark": "Public_AR_Current"},
        files={"addressFile": ("addresses.csv", buffer.getvalue(), "text/csv")},
        timeout=900,
    )
    resp.raise_for_status()
    found = {}
    for row in csv.reader(io.StringIO(resp.text)):
        # id, input, Match|No_Match|Tie, Exact|Non_Exact, matched address, "lon,lat", ...
        if len(row) >= 6 and row[2] == "Match" and row[5]:
            lon, lat = row[5].split(",")
            found[row[0]] = (float(lat), float(lon))
    return found


def import_prospects() -> None:
    licenses, left_out = load_licenses(LICENSE_CSV)
    centroids = load_zip_centroids(ZCTA_TXT)
    print(
        f"{len(licenses)} active retail licenses of relevant types statewide "
        f"({left_out} inactive or other license types left out)"
    )

    db = SessionLocal()
    try:
        accounts = db.execute(select(Account)).scalars().all()
        qb_customers, _ = load_quickbooks_customers(QUICKBOOKS_CUSTOMERS_XLS)
        customers = CustomerIndex(
            [(a.name, a.street_address or "", a.city or "", a.zip_code or "") for a in accounts]
            + [(c.name, c.street, c.city, c.zip_code) for c in qb_customers.values()]
        )
        grades = grade_all_accounts(db, datetime.now(tz=timezone.utc).date())
        strong_accounts = [
            a for a in accounts if a.latitude is not None and grades[a.id].grade in {"A", "B"}
        ]

        review: list[tuple[str, str, str, str]] = []
        candidates: list[tuple[License, AccountType]] = []
        counts = {"low_fit": 0, "customer": 0, "far_zip": 0, "duplicate": 0}
        # A prospect is unique by license number (DR-8): a license the file
        # repeats, or a data source already stored, is kept once, not stored
        # twice.
        seen_numbers = licenses_held_by_data_sources(db)
        for lic in licenses:
            if lic.number in seen_numbers:
                counts["duplicate"] += 1
                continue
            seen_numbers.add(lic.number)
            centroid = centroids.get(lic.zip_code)
            if centroid is None or haversine_miles(HOME_BASE_LAT, HOME_BASE_LON, *centroid) > (
                SERVICE_RADIUS_MILES + ZIP_PREFILTER_SLACK_MILES
            ):
                counts["far_zip"] += 1
                continue
            account_type = classify(lic)
            if account_type is None:
                counts["low_fit"] += 1
                continue
            if "keel" in lic.name.lower() or customers.is_customer(lic):
                counts["customer"] += 1
                review.append((lic.number, lic.name, lic.city, "already a customer"))
                continue
            candidates.append((lic, account_type))
        print(
            f"{len(candidates)} candidates near Keel Farms "
            f"({counts['far_zip']} in ZIP codes beyond the service radius, "
            f"{counts['low_fit']} convenience/gas/pharmacy left out, {counts['customer']} already customers, "
            f"{counts['duplicate']} repeated or already-stored license numbers)"
        )

        cache = BatchGeocodeCache(GEOCODE_CACHE_CSV)
        with httpx.Client() as client:
            cache.geocode_all([lic for lic, _ in candidates], client)

        placed_independents = [
            (a.latitude, a.longitude, first_word(a.name), a.name)
            for a in accounts
            if a.latitude is not None and chain_of(a.name) is None
        ]
        strong_points = [(a.latitude, a.longitude) for a in strong_accounts]
        prospects = []
        unplaced = beyond = same_spot = 0
        for lic, account_type in candidates:
            coords = cache.get(lic)
            if coords is None:
                unplaced += 1
                review.append((lic.number, lic.name, lic.city, "address not found by geocoder"))
                continue
            twin = same_spot_account(lic.name, coords, placed_independents)
            if twin:
                same_spot += 1
                review.append((lic.number, lic.name, lic.city, f"already a customer (same spot as {twin})"))
                continue
            if not within_reach(coords, strong_points):
                beyond += 1
                continue
            prospects.append(
                Prospect(
                    name=display_name(lic.name),
                    account_type=account_type,
                    city=lic.city.title(),
                    latitude=coords[0],
                    longitude=coords[1],
                    street_address=lic.street.title(),
                    zip_code=lic.zip_code,
                    license_number=lic.number,
                    license_series=lic.series,
                )
            )

        # Replace only what this importer loaded (and the synthetic seed,
        # which has no source either); data-source prospects stay.
        db.execute(delete(Prospect).where(Prospect.source_id.is_(None)))
        db.add_all(prospects)
        db.commit()
    finally:
        db.close()

    with open(REVIEW_CSV_OUT, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["license_number", "name", "city", "note"])
        writer.writerows(review)

    print(
        f"Loaded {len(prospects)} prospects ({beyond} outside the radius, "
        f"{same_spot} existing customers under another spelling, "
        f"{unplaced} addresses the geocoder couldn't place -- see {REVIEW_CSV_OUT.name})"
    )


if __name__ == "__main__":
    import_prospects()
