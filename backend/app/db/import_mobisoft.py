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
from difflib import SequenceMatcher
from pathlib import Path

import httpx

from app.db.base import Base, SessionLocal, engine
from app.db.models import Account, AccountType, Rep, RepRole, Visit

DATA_DIR = Path(__file__).resolve().parents[3] / "backend" / "data" / "raw"
MOBISOFT_CSV = DATA_DIR / "mobisoft" / "20260910SalesSurveys.csv"
PINATA_CSV = DATA_DIR / "pinata" / "REPORTDATAScrolltotherighttoseealldata_2026-9-11_1345.csv"
REVIEW_CSV_OUT = DATA_DIR / "geocoding_review.csv"
DUPLICATE_REVIEW_CSV_OUT = DATA_DIR / "duplicate_accounts_review.csv"

# Specification 1.1.2 -- candidate near-duplicate account names (e.g.
# "Publix #1681" vs "Publix1681") are flagged for manual review, not
# auto-merged (same "don't guess, ask a human" approach as geocoding
# below). Gated to same account_type (and city, when both are known) to
# cut false positives among generic single-word names.
FUZZY_DUPLICATE_THRESHOLD = 0.90

_NAME_PUNCTUATION_RE = re.compile(r"[^\w\s]")
_WHITESPACE_RE = re.compile(r"\s+")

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
STORE_NUMBER_RE = re.compile(r"^(Publix|ABC|Walmart|Total Wine)\s*#?\s*0*(\d+)", re.IGNORECASE)

# Best-effort keyword classifier, checked in order -- first match wins.
# Anything that doesn't match falls back to AccountType.OTHER rather than
# forcing a wrong guess (event venues, ambiguous names, etc.).
ACCOUNT_TYPE_RULES: list[tuple[re.Pattern, AccountType]] = [
    (re.compile(r"liquor|spirits|package store|bottle shop|total wine|\babc\b", re.IGNORECASE), AccountType.LIQUOR_STORE),
    (re.compile(r"\bpub\b|tavern|\btap\b|brewery|brewing|\bbar\b|saloon|billiards|beerbusters", re.IGNORECASE), AccountType.BAR),
    (re.compile(r"restaurant|\bgrill\b|bistro|eatery|\bcafe\b|kitchen|pizzeria|diner|oyster bar", re.IGNORECASE), AccountType.RESTAURANT),
    (
        re.compile(r"market|grocery|supermarket|publix|walmart|winn.?dixie|7-eleven|wawa|costco|target", re.IGNORECASE),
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
        # Mobisoft's export has no time component at all, just a calendar
        # date -- the intermediate naive datetime is immediately
        # truncated to .date(), so there's no real timezone ambiguity for
        # ruff's DTZ007 to catch here.
        return datetime.strptime(raw, "%m%d%Y").date()  # noqa: DTZ007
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


def normalize_account_name(name: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace -- deliberately
    does NOT strip store numbers (e.g. "Publix #1681"'s "1681"), since
    that's the one signal that distinguishes it from a different real
    store like "Publix #1682".
    """
    normalized = _NAME_PUNCTUATION_RE.sub("", name.lower())
    return _WHITESPACE_RE.sub(" ", normalized).strip()


def find_fuzzy_duplicate_pairs(
    accounts: list[Account], threshold: float = FUZZY_DUPLICATE_THRESHOLD
) -> list[tuple[str, str, float]]:
    normalized = [
        (account, normalize_account_name(account.name), parse_store_key(account.name)) for account in accounts
    ]
    pairs: list[tuple[str, str, float]] = []

    for i in range(len(normalized)):
        account_a, norm_a, key_a = normalized[i]
        for j in range(i + 1, len(normalized)):
            account_b, norm_b, key_b = normalized[j]
            if account_a.account_type != account_b.account_type:
                continue
            if account_a.city != "Unknown" and account_b.city != "Unknown" and account_a.city != account_b.city:
                continue

            if key_a is not None and key_b is not None:
                # Chain-store names (e.g. "Publix #1681" vs "Publix1681")
                # -- the store number is the one signal that tells two
                # real locations apart, so a plain text-similarity ratio
                # isn't reliable here (adjacent store numbers are still
                # a 1-character difference). Require an exact key match
                # instead of falling through to the fuzzy ratio below.
                if key_a == key_b:
                    pairs.append((account_a.name, account_b.name, 1.0))
                continue

            ratio = SequenceMatcher(None, norm_a, norm_b).ratio()
            if ratio >= threshold:
                pairs.append((account_a.name, account_b.name, round(ratio, 3)))

    return pairs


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
    """Idempotent: safe to re-run against a database that already has this
    (or earlier) data loaded -- Specification 1.1.2's measure is "import
    the same data twice and get zero duplicate records." Never wipes the
    database (no drop_all), since a real deployment may also hold manager-
    made RoutePlans and Account overrides that a destructive re-import
    would otherwise destroy.
    """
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
        reps_by_code: dict[str, Rep] = {}
        existing_reps_by_name = {rep.name: rep for rep in db.query(Rep).all()}
        for code in AGENT_CODES:
            name, role = AGENT_INFO[code]
            rep = existing_reps_by_name.get(name)
            if rep is None:
                rep = Rep(name=name, role=role, hire_date=None)
                db.add(rep)
                db.flush()
                existing_reps_by_name[name] = rep
            reps_by_code[code] = rep

        accounts_by_name: dict[str, Account] = {a.name: a for a in db.query(Account).all()}
        new_account_count = 0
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

                    account = Account(
                        name=cust_name,
                        account_type=account_type,
                        city=city,
                        latitude=latitude,
                        longitude=longitude,
                        rep=reps_by_code[primary_agent_by_customer[cust_name]],
                    )
                    db.add(account)
                    db.flush()
                    accounts_by_name[cust_name] = account
                    new_account_count += 1

        db.flush()

        # Visit idempotency: the source data has no natural row id, so a
        # plain "does a matching visit already exist" check isn't enough --
        # two genuinely separate same-day zero-sale visits at the same
        # account would look identical on that check alone. Compare counts
        # per fingerprint instead, and only insert the delta.
        existing_visit_counts: Counter = Counter()
        for visit in db.query(Visit).all():
            existing_visit_counts[
                (visit.account_id, visit.rep_id, visit.visit_date, visit.sale_amount, visit.is_new_pod)
            ] += 1

        batch_visit_counts: Counter = Counter()
        visits_added = 0
        for row in rows:
            cust_name = row["CustName"].strip()
            account = accounts_by_name[cust_name]
            rep = reps_by_code[row["ActiveAgent"]]
            visit_date = parse_mobisoft_date(row["DocDate"])
            sale_amount = parse_amount(row.get("InvocieAmount", ""))
            new_pod = is_new_pod(row.get("Incentive", ""))
            fingerprint = (account.id, rep.id, visit_date, sale_amount, new_pod)

            batch_visit_counts[fingerprint] += 1
            if batch_visit_counts[fingerprint] > existing_visit_counts[fingerprint]:
                db.add(
                    Visit(
                        account=account,
                        rep=rep,
                        visit_date=visit_date,
                        sale_amount=sale_amount,
                        dwell_minutes=None,
                        is_new_pod=new_pod,
                    )
                )
                visits_added += 1

        db.commit()

        all_accounts = db.query(Account).all()

        unresolved_unique = sorted(a.name for a in all_accounts if a.latitude is None)
        with open(REVIEW_CSV_OUT, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["account_name", "note"])
            for name in unresolved_unique:
                writer.writerow([name, "no address resolved from Pinata data -- needs manual geocoding"])

        duplicate_pairs = find_fuzzy_duplicate_pairs(all_accounts)
        with open(DUPLICATE_REVIEW_CSV_OUT, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["account_name_a", "account_name_b", "similarity"])
            for name_a, name_b, ratio in duplicate_pairs:
                writer.writerow([name_a, name_b, ratio])

        print(
            f"Imported {new_account_count} new accounts ({len(all_accounts)} total), "
            f"{visits_added} new visits ({len(rows)} rows processed).\n"
            f"Geocoded {geocoded_count} newly-added accounts this run. Unresolved: "
            f"{len(unresolved_unique)} (see {REVIEW_CSV_OUT}).\n"
            f"Possible duplicate account names: {len(duplicate_pairs)} (see {DUPLICATE_REVIEW_CSV_OUT})."
        )
    finally:
        db.close()


if __name__ == "__main__":
    import_data()
