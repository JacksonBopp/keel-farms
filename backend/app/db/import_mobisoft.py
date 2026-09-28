"""Import real Keel Farms account/visit data from the Mobisoft CRM export.

Sibling to seed.py, not a replacement for it -- seed.py's synthetic data
stays in place for the hosted demo build (docs/deploy-demo.md requires
synthetic-only data there). Run this against a local/real dev database
instead:

    python -m app.db.import_mobisoft

Mobisoft has no address field at all, so most accounts can't be geocoded
with confidence from this data alone. Rather than guess coordinates (a
wrong pin on a client-facing map is worse than a missing one), this only
geocodes accounts that resolve to a real street address via the Piñata
export's ADDRESS/CITY/STATE/ZIP columns (which cover Publix/ABC Fine Wine
& Spirits stores identifiable by store number). Everything else still
imports -- visible in every table/performance view -- with latitude/
longitude left None, and gets listed in geocoding_review.csv for manual
follow-up.

Also: the sponsor described 3 field reps (1 sales/upsell, 2 route/pedal),
but the export has 4 distinct ActiveAgent codes. Partially confirmed with
the sponsor at the 2026-09-17 meeting -- see AGENT_INFO below. 0001 is
Carlos (senior sales rep); 0002/0003's real names and 0003's role are
still unconfirmed, and 0004 is a former (inactive) rep kept only for its
historical visits.
"""

import csv
import re
import time
from collections import Counter
from datetime import date, datetime
from pathlib import Path

import httpx

from app.db.base import Base, SessionLocal, engine
from app.db.models import Account, AccountType, Rep, RepRole, Visit

DATA_DIR = Path(__file__).resolve().parents[3] / "backend" / "data" / "raw"
MOBISOFT_CSV = DATA_DIR / "mobisoft" / "20260910SalesSurveys.csv"
PINATA_CSV = DATA_DIR / "pinata" / "REPORTDATAScrolltotherighttoseealldata_2026-9-11_1345.csv"
REVIEW_CSV_OUT = DATA_DIR / "geocoding_review.csv"

AGENT_CODES = ["0001", "0002", "0003", "0004"]

# Confirmed with the sponsor at the 2026-09-17 meeting:
# - 0001 is Carlos, a senior/long-tenured sales rep -- matches the data
#   (highest volume AND highest average sale of the four codes).
# - 0002 covers longer-distance routes -- consistent with a route/pedal
#   role. Real name not yet confirmed.
# - 0003 was described as "also a sales rep," but its visit data (92%
#   zero-sale rate, $17 avg/stop) looks much more like the route/pedal
#   pattern than 0001's -- worth flagging back to the sponsor rather than
#   fully trusting either signal alone. Real name not yet confirmed.
# - 0004 is inactive (former rep) -- historical visits only, no real name
#   given. Role is a placeholder since it no longer matters operationally.
# None of the four have a confirmed exact hire date yet (Carlos is only
# known to have "been with them a long time") -- hire_date is left None
# rather than guessed, so the dashboard doesn't show a fabricated tenure.
AGENT_INFO: dict[str, tuple[str, RepRole]] = {
    "0001": ("Carlos", RepRole.SALES_UPSELL),
    "0002": ("Agent 0002 (long-distance route)", RepRole.ROUTE_PEDAL),
    "0003": ("Agent 0003 (role unconfirmed -- see comment above)", RepRole.SALES_UPSELL),
    "0004": ("Agent 0004 (inactive)", RepRole.ROUTE_PEDAL),
}

# OpenStreetMap Nominatim -- same service already used for HOME_BASE_LAT/LON
# in app.core.constants. Usage policy caps this at 1 request/second.
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_DELAY_SECONDS = 1.1
NOMINATIM_USER_AGENT = "keel-farms-senior-project-import/1.0"

# Matches "Publix #1681", "ABC 004", "Total Wine #0934", "Walmart #2740" --
# the chain+store-number accounts that can be cross-referenced against the
# Piñata address book. Leading zeros are stripped so "#0793" and "793"
# compare equal.
STORE_NUMBER_RE = re.compile(r"^(Publix|ABC|Walmart|Total Wine)\s*#?\s*0*(\d+)", re.I)

# Best-effort keyword classifier, checked in order -- first match wins.
# Anything that doesn't match falls back to AccountType.OTHER rather than
# forcing a wrong guess (event venues, ambiguous names, etc.).
ACCOUNT_TYPE_RULES: list[tuple[re.Pattern, AccountType]] = [
    (re.compile(r"liquor|spirits|package store|bottle shop|total wine|\babc\b", re.I), AccountType.LIQUOR_STORE),
    (re.compile(r"\bpub\b|tavern|\btap\b|brewery|brewing|\bbar\b|saloon|billiards|beerbusters", re.I), AccountType.BAR),
    (re.compile(r"restaurant|\bgrill\b|bistro|eatery|\bcafe\b|kitchen|pizzeria|diner|oyster bar", re.I), AccountType.RESTAURANT),
    (
        re.compile(r"market|grocery|supermarket|publix|walmart|winn.?dixie|7-eleven|wawa|costco|target", re.I),
        AccountType.GROCERY,
    ),
]


def classify_account_type(name: str) -> AccountType:
    for pattern, account_type in ACCOUNT_TYPE_RULES:
        if pattern.search(name):
            return account_type
    return AccountType.OTHER


def parse_store_key(name: str) -> tuple[str, int] | None:
    match = STORE_NUMBER_RE.match(name.strip())
    if not match:
        return None
    return (match.group(1).lower().replace(" ", ""), int(match.group(2)))


def build_pinata_address_book(path: Path) -> dict[tuple[str, int], str]:
    """Store-number -> street address, built from Piñata gig reports that
    happen to carry a real address for the location they demoed at.
    """
    book: dict[tuple[str, int], str] = {}
    with open(path, encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            key = parse_store_key(row.get("LOCATION_NAME", ""))
            address = (row.get("ADDRESS") or "").strip()
            if key and address:
                book[key] = address
    return book


def city_from_address(address: str) -> str:
    # "1090 Spirit Lake Rd, Winter Haven, FL 33880, USA" -> "Winter Haven"
    parts = [p.strip() for p in address.split(",")]
    return parts[-3] if len(parts) >= 3 else "Unknown"


_geocode_cache: dict[str, tuple[float, float] | None] = {}


def geocode_address(address: str, client: httpx.Client) -> tuple[float, float] | None:
    if address in _geocode_cache:
        return _geocode_cache[address]
    time.sleep(NOMINATIM_DELAY_SECONDS)
    try:
        resp = client.get(
            NOMINATIM_URL,
            params={"q": address, "format": "json", "limit": 1},
            headers={"User-Agent": NOMINATIM_USER_AGENT},
            timeout=10,
        )
        resp.raise_for_status()
        results = resp.json()
    except httpx.HTTPError:
        results = []
    coords = (float(results[0]["lat"]), float(results[0]["lon"])) if results else None
    _geocode_cache[address] = coords
    return coords


def parse_mobisoft_date(raw: str) -> date | None:
    raw = raw.strip()
    if len(raw) != 8 or not raw.isdigit():
        return None
    try:
        return datetime.strptime(raw, "%m%d%Y").date()
    except ValueError:
        return None


def parse_amount(raw: str) -> float:
    raw = (raw or "").strip()
    if not raw:
        return 0.0
    try:
        return float(raw)
    except ValueError:
        return 0.0


def is_new_pod(incentive: str) -> bool:
    """Incentive is a comma-separated set of tags on the row (e.g. "New
    POD,Fast Start Activation"), not a single value -- a plain equality
    check would miss most of them. Specification 2.3.1.
    """
    return "new pod" in (incentive or "").lower()


def load_valid_rows(path: Path) -> list[dict]:
    """Reads the CSV, dropping rows that aren't real data -- e.g. an
    embedded duplicate header row found mid-file in the current export
    (ActiveAgent literally appears as a value), or rows with an
    unparseable visit date.
    """
    rows = []
    with open(path, encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            if row.get("ActiveAgent") not in AGENT_CODES:
                continue
            if parse_mobisoft_date(row.get("DocDate", "")) is None:
                continue
            rows.append(row)
    return rows


def import_data() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    address_book = build_pinata_address_book(PINATA_CSV)
    rows = load_valid_rows(MOBISOFT_CSV)

    # An account's "assigned rep" (Account.rep_id) is the agent who shows
    # up most often across its rows -- real accounts are sometimes visited
    # by more than one agent code over time (~1 in 5 in this export), but
    # each individual Visit still records its own actual rep below, so
    # rep-level performance numbers stay accurate regardless of this
    # per-account simplification.
    agents_by_customer: dict[str, Counter] = {}
    for row in rows:
        cust_name = row["CustName"].strip()
        agents_by_customer.setdefault(cust_name, Counter())[row["ActiveAgent"]] += 1
    primary_agent_by_customer = {name: counts.most_common(1)[0][0] for name, counts in agents_by_customer.items()}

    db = SessionLocal()
    try:
        reps_by_code = {
            code: Rep(name=AGENT_INFO[code][0], role=AGENT_INFO[code][1], hire_date=None)
            for code in AGENT_CODES
        }
        db.add_all(reps_by_code.values())
        db.flush()

        accounts_by_name: dict[str, Account] = {}
        unresolved: list[str] = []
        geocoded_count = 0

        with httpx.Client() as client:
            for row in rows:
                cust_name = row["CustName"].strip()

                if cust_name not in accounts_by_name:
                    account_type = classify_account_type(cust_name)
                    key = parse_store_key(cust_name)
                    latitude = longitude = None
                    city = "Unknown"

                    if key is not None and key in address_book:
                        address = address_book[key]
                        city = city_from_address(address)
                        coords = geocode_address(address, client)
                        if coords is not None:
                            latitude, longitude = coords
                            geocoded_count += 1

                    if latitude is None:
                        unresolved.append(cust_name)

                    account = Account(
                        name=cust_name,
                        account_type=account_type,
                        city=city,
                        latitude=latitude,
                        longitude=longitude,
                        rep=reps_by_code[primary_agent_by_customer[cust_name]],
                    )
                    db.add(account)
                    accounts_by_name[cust_name] = account

                db.add(
                    Visit(
                        account=accounts_by_name[cust_name],
                        rep=reps_by_code[row["ActiveAgent"]],
                        visit_date=parse_mobisoft_date(row["DocDate"]),
                        sale_amount=parse_amount(row.get("InvocieAmount", "")),
                        dwell_minutes=None,
                        is_new_pod=is_new_pod(row.get("Incentive", "")),
                    )
                )

        db.commit()

        unresolved_unique = sorted(set(unresolved))
        with open(REVIEW_CSV_OUT, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["account_name", "note"])
            for name in unresolved_unique:
                writer.writerow([name, "no address resolved from Pinata data -- needs manual geocoding"])

        print(
            f"Imported {len(reps_by_code)} placeholder reps, {len(accounts_by_name)} accounts, "
            f"{len(rows)} visits.\n"
            f"Geocoded: {geocoded_count} accounts. Unresolved: {len(unresolved_unique)} "
            f"(see {REVIEW_CSV_OUT})."
        )
    finally:
        db.close()


if __name__ == "__main__":
    import_data()
