"""Import real Keel Farms account/visit data from the Mobisoft CRM export.

Sibling to seed.py, not a replacement for it -- seed.py's synthetic data
stays in place for the hosted demo build (docs/deploy-demo.md requires
synthetic-only data there). Run this against a local/real dev database
instead:

    python -m app.db.import_mobisoft

Mobisoft has no address field at all. Addresses come from the QuickBooks
customer list (customer_data/Customers (1).xls, shared by the sponsor on
2026-09-17), matched to Mobisoft customer names via account_matching.py;
the Piñata export's store-number addresses are a fallback for anything
QuickBooks can't place. Accounts that still can't be placed import with
latitude/longitude left None -- visible in every table, excluded only from
the map and routing -- and are listed in geocoding_review.csv. A wrong pin
on a client-facing map is worse than a missing one, so nothing is guessed.

Every run also re-checks existing accounts that are missing an address,
so dropping in a newer customer list fills them in without a reset.

The export file itself (.csv or .xlsx) is parsed and checked by
mobisoft_reader.py. Rows it can't use are listed in
mobisoft_row_problems.csv rather than silently skipped. A row from an
agent code the database doesn't know yet is still imported, under a new
rep for a manager to name (see ensure_reps).

A visit is one account on one day (AGENTS D8): a rep may file several
surveys on one visit, so they're combined, with the day's largest invoice
as its order (see combine_day). Surveys of Type "Call" are stored as calls,
never visits (AGENTS D9, D21). Every run is also recorded in the database
(ImportBatch, with its ImportRowProblems) so the app can show the import
history and the rows that need fixing.
"""

import csv
import hashlib
import json
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

import httpx
import openpyxl
import xlrd

from app.db.base import Base, SessionLocal, engine
from app.db.mobisoft_reader import (
    AGENT_CODE_WIDTH,
    COLUMN_MAP_PATH,
    ColumnMap,
    SurveyRow,
    read_survey_export,
)
from app.db.models import (
    Account,
    AccountGradeHistory,
    AccountType,
    Call,
    ImportBatch,
    ImportRowProblem,
    LocationSource,
    Rep,
    RepRole,
    SourceRow,
    Visit,
)
from app.db.source_rows import IncomingRow, held_keys, reconcile
from app.services.account_matching import NameIndex, NameMatch
from app.services.grade_history import record_grades

DATA_DIR = Path(__file__).resolve().parents[3] / "backend" / "data" / "raw"
MOBISOFT_CSV = DATA_DIR / "mobisoft" / "20260910SalesSurveys.csv"
PINATA_CSV = DATA_DIR / "pinata" / "REPORTDATAScrolltotherighttoseealldata_2026-9-11_1345.csv"
QUICKBOOKS_CUSTOMERS_XLS = DATA_DIR / "customer_data" / "Customers (1).xls"
REVIEW_CSV_OUT = DATA_DIR / "geocoding_review.csv"
DUPLICATE_REVIEW_CSV_OUT = DATA_DIR / "duplicate_accounts_review.csv"
MATCHING_REVIEW_CSV_OUT = DATA_DIR / "account_matching_review.csv"
GEOCODE_CACHE_CSV = DATA_DIR / "geocode_cache.csv"
SPONSOR_ROUTE_SHEET = DATA_DIR / "sponsor" / "2026 Route Optimization.xlsx"
REP_REVIEW_CSV_OUT = DATA_DIR / "rep_assignment_review.csv"
ROW_PROBLEMS_CSV_OUT = DATA_DIR / "mobisoft_row_problems.csv"
# ImportBatch.source for this importer.
IMPORT_SOURCE = "mobisoft_surveys"

# Specification 1.1.2 -- candidate near-duplicate account names (e.g.
# "Publix #4417" vs "Publix4417") are flagged for manual review, not
# auto-merged (same "don't guess, ask a human" approach as geocoding
# below). Gated to same account_type (and city, when both are known) to
# cut false positives among generic single-word names.
FUZZY_DUPLICATE_THRESHOLD = 0.90

_NAME_PUNCTUATION_RE = re.compile(r"[^\w\s]")
_WHITESPACE_RE = re.compile(r"\s+")

@dataclass(frozen=True)
class KnownRep:
    name: str
    role: RepRole | None
    is_active: bool = True


# Reps live in the database (AGENTS D19). The first time an agent code
# appears, its rep is named from KNOWN_REPS_JSON when that local file lists
# it -- the sponsor's own rep names and roles, kept with the rest of the real
# data under data/raw/ and never in the repository (S-N1.1). Any other code
# gets a placeholder, "Agent 0005", for a manager to name on the Reps screen.
# Either way the database wins afterwards: a manager's rename, role change
# or "has left" is never overwritten by a later import.
#
# The file maps each code to {"name", "role" ("sales_upsell", "route_pedal"
# or null), "is_active"}. The codes were matched to names from the
# sponsor's route sheet, whose Rep column agrees with Mobisoft's primary
# agent code on nearly every account the two share; one code has no
# consistent name there, which fits the sponsor describing it as a former
# rep. No exact hire dates are known, so hire_date stays None rather than
# showing a made-up tenure.
KNOWN_REPS_JSON = DATA_DIR / "sponsor" / "known_reps.json"


def load_known_reps(path: Path | None = None) -> dict[str, KnownRep]:
    """Agent code -> the rep to create for it, from KNOWN_REPS_JSON; none
    when there is no such file (the public repository, the demo)."""
    path = path or KNOWN_REPS_JSON
    if not path.exists():
        return {}
    entries = json.loads(path.read_text(encoding="utf-8"))
    return {
        str(code).zfill(AGENT_CODE_WIDTH): KnownRep(
            name=entry["name"],
            role=RepRole(entry["role"]) if entry.get("role") else None,
            is_active=bool(entry.get("is_active", True)),
        )
        for code, entry in entries.items()
    }


# QuickBooks' own customer type is more reliable than name keywords for
# chain stores. "Independent" and blank fall through to the keyword rules.
QUICKBOOKS_TYPE_TO_ACCOUNT_TYPE: dict[str, AccountType] = {
    "Publix DSD": AccountType.GROCERY,
    "Publix Warehouse": AccountType.GROCERY,
    "Walmart DSD": AccountType.GROCERY,
    "Winn Dixie DSD": AccountType.GROCERY,
    "Total Wine DSD": AccountType.LIQUOR_STORE,
}

# OpenStreetMap Nominatim -- same service already used for HOME_BASE_LAT/LON
# in app.core.constants. Usage policy caps this at 1 request/second.
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_DELAY_SECONDS = 1.1
NOMINATIM_USER_AGENT = "keel-farms-senior-project-import/1.0"
# When OpenStreetMap can't find a house number it falls back to the road
# (a point somewhere along Park Blvd, miles from the store), or to the
# town/ZIP area. Those are treated as misses, never used as a pin.
NOT_A_LOCATION = {"highway", "place", "boundary"}

# US Census Bureau geocoder -- free, no key, built from the Census street
# database. OpenStreetMap's US house-number coverage is patchy (it missed
# 86 of ~430 real customer addresses), so this is the fallback.
CENSUS_GEOCODER_URL = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
CENSUS_DELAY_SECONDS = 0.2

# Matches "Publix #4417", "ABC 004", "Total Wine #0412", "Walmart #3906" --
# the chain+store-number accounts that can be cross-referenced against the
# Piñata address book. Leading zeros are stripped so "#0793" and "793"
# compare equal.
STORE_NUMBER_RE = re.compile(r"^(Publix|ABC|Walmart|Total Wine)\s*#?\s*0*(\d+)", re.IGNORECASE)

# Best-effort keyword classifier, checked in order -- first match wins.
# Anything that doesn't match falls back to AccountType.OTHER rather than
# forcing a wrong guess (event venues, ambiguous names, etc.).
ACCOUNT_TYPE_RULES: list[tuple[re.Pattern, AccountType]] = [
    (re.compile(r"liquor|spirits|package store|bottle shop|total wine|\babc\b", re.IGNORECASE), AccountType.LIQUOR_STORE),
    (re.compile(r"\bpub\b|tavern|\btap\b|brewery|brewing|\bbar\b|saloon|billiards|^beer\w+\b", re.IGNORECASE), AccountType.BAR),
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
    happen to carry a real address for the location they demoed at. Empty
    if the file isn't present (e.g. on a server that only gets uploads).
    """
    book: dict[tuple[str, int], str] = {}
    if not path.exists():
        return book
    with open(path, encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            key = parse_store_key(row.get("LOCATION_NAME", ""))
            address = (row.get("ADDRESS") or "").strip()
            if key and address:
                book[key] = address
    return book


def city_from_address(address: str) -> str:
    # "500 Lakeview Rd, Winter Haven, FL 33880, USA" -> "Winter Haven"
    parts = [p.strip() for p in address.split(",")]
    return parts[-3] if len(parts) >= 3 else "Unknown"


class GeocodeCache:
    """Nominatim lookups, remembered on disk between runs.

    Nominatim's usage policy allows one request per second, so a few hundred
    addresses take several minutes. Caching results (including "not found")
    in geocode_cache.csv means a re-run only pays for addresses it has never
    seen. The file lives under data/raw/ and is never committed.
    """

    def __init__(self, path: Path):
        self.path = path
        self.lookups = 0
        self._cache: dict[str, tuple[float, float] | None] = {}
        if path.exists():
            with open(path, encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    self._cache[row["query"]] = (
                        (float(row["lat"]), float(row["lon"])) if row["lat"] and row["lon"] else None
                    )

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["query", "lat", "lon"])
            for query, coords in sorted(self._cache.items()):
                writer.writerow([query, *(coords if coords else ("", ""))])

    def geocode(self, query: str, client: httpx.Client) -> tuple[float, float] | None:
        """OpenStreetMap first, then the Census geocoder if it misses. Each
        provider's answer is cached under its own key, so a provider is
        never asked twice about the same address.
        """
        for provider, lookup in (("", self._nominatim), ("census|", self._census)):
            key = provider + query
            if key not in self._cache:
                found = lookup(query, client)
                if found is _NETWORK_ERROR:
                    continue  # not cached: a network failure isn't evidence the address is bad
                self._cache[key] = found
            if self._cache[key]:
                return self._cache[key]
        return None

    def _nominatim(self, query: str, client: httpx.Client):
        time.sleep(NOMINATIM_DELAY_SECONDS)
        self.lookups += 1
        try:
            resp = client.get(
                NOMINATIM_URL,
                params={"q": query, "format": "jsonv2", "limit": 1, "countrycodes": "us"},
                headers={"User-Agent": NOMINATIM_USER_AGENT},
                timeout=10,
            )
            resp.raise_for_status()
            results = resp.json()
        except httpx.HTTPError:
            return _NETWORK_ERROR
        if not results or results[0].get("category") in NOT_A_LOCATION:
            return None
        return (float(results[0]["lat"]), float(results[0]["lon"]))

    def geocode_business(
        self, name: str, street: str, city: str, state: str, zip_code: str, client: httpx.Client
    ) -> tuple[float, float] | None:
        """Last resort when no address lookup lands: search OpenStreetMap
        for the business by name in its city, and accept only a result
        that pick_business_result can tie to this exact store."""
        query = f"{business_name(name)}, {city}, {state}"
        key = f"osmname|{query}|{street}|{zip_code}"
        if key not in self._cache:
            time.sleep(NOMINATIM_DELAY_SECONDS)
            self.lookups += 1
            try:
                resp = client.get(
                    NOMINATIM_URL,
                    params={"q": query, "format": "jsonv2", "limit": 5, "countrycodes": "us"},
                    headers={"User-Agent": NOMINATIM_USER_AGENT},
                    timeout=10,
                )
                resp.raise_for_status()
                results = resp.json()
            except httpx.HTTPError:
                return None  # not cached: a network failure isn't evidence
            best = pick_business_result(results, street, zip_code)
            self._cache[key] = (float(best["lat"]), float(best["lon"])) if best else None
        return self._cache[key]

    def _census(self, query: str, client: httpx.Client):
        time.sleep(CENSUS_DELAY_SECONDS)
        self.lookups += 1
        try:
            resp = client.get(
                CENSUS_GEOCODER_URL,
                params={"address": query, "benchmark": "Public_AR_Current", "format": "json"},
                timeout=15,
            )
            resp.raise_for_status()
            matches = resp.json()["result"]["addressMatches"]
        except (httpx.HTTPError, KeyError, ValueError):
            return _NETWORK_ERROR
        if not matches:
            return None
        point = matches[0]["coordinates"]
        return (float(point["y"]), float(point["x"]))


_NETWORK_ERROR = object()


_UNIT_RE = re.compile(r"\s*(?:#|suite|ste\.?|unit|apt\.?)\s*[\w-]+\s*$", re.IGNORECASE)
_BUILDING_SUFFIX_RE = re.compile(r"^(\d+)-\w+\b")


_STORE_NUMBER_IN_NAME_RE = re.compile(r"#\s*\w+")
_COMPANY_SUFFIX_RE = re.compile(r"\b(?:llc|inc|co|company|corp)\b\.?", re.IGNORECASE)
_HOUSE_NUMBER_RE = re.compile(r"^\s*(\d+)")


def business_name(name: str) -> str:
    """'Publix #4420' -> 'Publix'; 'Sunset Brewing Co' -> 'Sunset Brewing'."""
    plain = _COMPANY_SUFFIX_RE.sub("", _STORE_NUMBER_IN_NAME_RE.sub("", name))
    return _WHITESPACE_RE.sub(" ", plain).strip()


def business_query(name: str, street: str, city: str, state: str, zip_code: str) -> str:
    """'Publix #4420' at '1200 Orange Blvd' -> 'Publix, 1200 Orange Blvd, Zephyrhills, FL 33541'.
    OpenStreetMap often maps the store itself even when it can't place the
    house number; the street keeps it from matching another branch."""
    first_line = street.split(",")[0].strip()
    return f"{business_name(name)}, {first_line}, {city}, {state} {zip_code}".strip()


def pick_business_result(results: list[dict], street: str, zip_code: str) -> dict | None:
    """From a name-and-city search, the result that is verifiably this
    store: its address has our house number (OpenStreetMap sometimes files
    a store under the plaza's side street, so the street name can differ),
    or it's the only real place found and it's in our ZIP code."""
    places = [r for r in results if r.get("category") not in NOT_A_LOCATION]
    house = _HOUSE_NUMBER_RE.match(street or "")
    if house:
        for r in places:
            if re.search(rf"(?:^|, ){house.group(1)},", r.get("display_name", "")):
                return r
    if len(places) == 1 and zip_code and zip_code in places[0].get("display_name", ""):
        return places[0]
    return None


def address_queries(street: str, city: str, state: str, zip_code: str) -> list[str]:
    """Most specific first. Nominatim often misses addresses carrying a unit
    ("Suite 4") or building suffix ("9832-1 Little Rd"), so a cleaned
    variant is tried before giving up. Never falls back to a city or zip
    centroid -- that would put a pin on the wrong street.
    """
    tail = ", ".join(part for part in (city, f"{state} {zip_code}".strip()) if part)
    queries = [f"{street}, {tail}"]
    # "450 Shore Dr, Units B & C" -> "450 Shore Dr"
    first_line = street.split(",")[0]
    cleaned = _BUILDING_SUFFIX_RE.sub(r"\1", _UNIT_RE.sub("", first_line)).strip()
    if cleaned and cleaned != street:
        queries.append(f"{cleaned}, {tail}")
    return queries


@dataclass(frozen=True)
class QuickBooksCustomer:
    name: str
    street: str
    city: str
    state: str
    zip_code: str
    customer_type: str


def _cell(sheet, row: int, col: int) -> str:
    value = sheet.cell_value(row, col)
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # zip codes arrive as 33563.0
    return str(value).strip()


def load_quickbooks_customers(path: Path) -> tuple[dict[str, QuickBooksCustomer], NameIndex]:
    """The QuickBooks customer list, indexed under both its display name and
    its company name. Returns empty results if the file isn't present, so
    the importer still runs for anyone who doesn't have it locally.
    """
    if not path.exists():
        return {}, NameIndex([])
    sheet = xlrd.open_workbook(str(path)).sheet_by_index(0)
    header = [str(h).strip() for h in sheet.row_values(0)]
    col = {name: header.index(name) for name in header}

    customers: dict[str, QuickBooksCustomer] = {}
    aliases: list[tuple[str, str]] = []
    for row in range(1, sheet.nrows):
        name = _cell(sheet, row, col["Name"])
        if not name:
            continue
        # Some QuickBooks addresses put the suite on a second line.
        street_lines = _cell(sheet, row, col["Street Address"]).splitlines()
        customers[name] = QuickBooksCustomer(
            name=name,
            street=", ".join(line.strip() for line in street_lines if line.strip()),
            city=_cell(sheet, row, col["City"]),
            state=_cell(sheet, row, col["State"]),
            zip_code=_cell(sheet, row, col["Zip"]),
            customer_type=_cell(sheet, row, col["Customer type"]),
        )
        aliases.append((name, name))
        aliases.append((_cell(sheet, row, col["Company name"]), name))
    return customers, NameIndex(aliases)


def is_new_pod(incentives: tuple[str, ...]) -> bool:
    """Incentive is a comma-separated set of tags on the row (e.g. "New
    POD,Fast Start Activation"), which the reader splits into a tuple --
    "New POD" is one tag among them. Specification 2.3.1.
    """
    return any(tag.lower() == "new pod" for tag in incentives)


def normalize_account_name(name: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace -- deliberately
    does NOT strip store numbers (e.g. "Publix #4417"'s "4417"), since
    that's the one signal that distinguishes it from a different real
    store like "Publix #4418".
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
                # Chain-store names (e.g. "Publix #4417" vs "Publix4417")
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


@dataclass(frozen=True)
class RowProblem:
    line: int
    # "error": the row was left out. "note": imported, but worth a look.
    severity: str
    message: str
    raw_cells: dict[str, str]


@dataclass(frozen=True)
class LoadedExport:
    rows: list[SurveyRow]  # usable rows
    problems: list[RowProblem]
    # Every survey (DocNum) the file contained, used or not -- a survey
    # that's present but left out (e.g. its rows disagree, or one couldn't
    # be parsed) isn't "missing" from the export.
    surveys_in_file: set[str]


# Fields every row of one survey must agree on: a survey is one person's
# visit to one customer on one day.
_SURVEY_FIELDS = ("cust_code", "cust_name", "visit_date", "agent_code")


def load_valid_rows(path: Path) -> LoadedExport:
    return load_export(path.name, path.read_bytes())


def load_export(filename: str, content: bytes) -> LoadedExport:
    """The export's usable rows, plus a RowProblem for every row left out --
    rows mobisoft_reader.py rejects, and surveys whose rows disagree on
    customer, date or rep -- and a note for every row the reader had to
    realign. Raises MobisoftFileError if the file can't be read at all.
    """
    result = read_survey_export(filename, content)
    problems = [RowProblem(e.row_number, "error", e.message, e.raw) for e in result.errors]

    by_survey: dict[str, list[SurveyRow]] = {}
    for row in result.rows:
        by_survey.setdefault(row.survey_id, []).append(row)
    rows = []
    for survey_id, survey_rows in by_survey.items():
        if len({tuple(getattr(r, f) for f in _SURVEY_FIELDS) for r in survey_rows}) > 1:
            message = f"Rows of survey {survey_id} disagree on customer, date or rep -- survey left out"
            problems += [RowProblem(r.row_number, "error", message, r.raw) for r in survey_rows]
            continue
        rows += survey_rows
    rows.sort(key=lambda r: r.row_number)

    realigned = set(result.realigned_rows)
    problems += [
        RowProblem(row.row_number, "note", "Customer name contained a comma; row realigned", row.raw)
        for row in result.rows
        if row.row_number in realigned
    ]
    survey_column = ColumnMap.load().columns["survey_id"]
    unreadable = {e.raw.get(survey_column, "").strip() for e in result.errors}
    return LoadedExport(
        rows=rows,
        problems=sorted(problems, key=lambda p: (p.line, p.severity)),
        surveys_in_file=set(by_survey) | {str(int(d)) for d in unreadable if d.isdigit()},
    )


def survey_values(rows: list[SurveyRow]) -> dict:
    """One survey's parsed fields as plain JSON values -- what a re-upload is
    compared on (see source_rows.py), so .csv and .xlsx copies of the same
    data match even though their raw cell text differs. Its invoices are
    listed in invoice-number order, so file order doesn't matter."""
    first = rows[0]
    return {
        "survey_id": first.survey_id,
        "cust_code": first.cust_code,
        "cust_name": first.cust_name,
        "agent_code": first.agent_code,
        "visit_date": first.visit_date.isoformat(),
        "lines": [
            {
                "invoice_no": r.invoice_no,
                "invoice_date": r.invoice_date.isoformat() if r.invoice_date else None,
                "invoice_amount": r.invoice_amount,
                "contact_type": r.contact_type,
                "incentives": list(r.incentives),
                "sku_flavor": r.sku_flavor,
                "demo_requested": r.demo_requested,
            }
            for r in sorted(rows, key=lambda r: r.invoice_no or "")
        ],
    }


def survey_records(rows: list[SurveyRow]) -> list[IncomingRow]:
    """The usable rows grouped into one record per survey, keyed by DocNum."""
    by_survey: dict[str, list[SurveyRow]] = {}
    for row in rows:
        by_survey.setdefault(row.survey_id, []).append(row)
    return [
        IncomingRow(
            survey_id,
            survey_values(survey_rows),
            [r.raw for r in sorted(survey_rows, key=lambda r: r.invoice_no or "")],
        )
        for survey_id, survey_rows in by_survey.items()
    ]


def ensure_accounts(
    db, rows: list[SurveyRow], reps_by_code: dict[str, Rep]
) -> tuple[dict[str, Account], int, list[RowProblem]]:
    """Every customer code in the file -> its account. Accounts are found by
    Mobisoft customer code, never by name: Mobisoft lets a customer be
    re-spelled, and that must not create a second account.

    A code seen for the first time first looks for an account with no code
    under one of the code's spellings (added by hand, or by the route-sheet
    import) and gives it the code; otherwise a new account is created,
    named with the spelling on the code's latest survey and assigned to the
    agent who filed most of its surveys. An existing account's name is
    never changed; a different spelling in Mobisoft gets a note instead.
    Returns the map, the number of new accounts, and the notes.
    """
    by_survey_date = sorted(rows, key=lambda r: (r.visit_date, r.row_number))
    latest: dict[str, SurveyRow] = {}
    spellings: dict[str, list[str]] = defaultdict(list)
    agents: dict[str, Counter] = defaultdict(Counter)
    for row in reversed(by_survey_date):
        latest.setdefault(row.cust_code, row)
        if row.cust_name not in spellings[row.cust_code]:
            spellings[row.cust_code].append(row.cust_name)  # newest first
        agents[row.cust_code][row.agent_code] += 1

    accounts = db.query(Account).all()
    by_code = {a.mobisoft_code: a for a in accounts if a.mobisoft_code}
    uncoded_by_name = {a.name: a for a in accounts if not a.mobisoft_code}
    notes: list[RowProblem] = []
    new_count = 0
    for code in sorted(latest):
        row = latest[code]
        account = by_code.get(code)
        if account is None:
            account = next((uncoded_by_name.pop(n) for n in spellings[code] if n in uncoded_by_name), None)
            if account is None:
                if row.cust_name in {a.name for a in by_code.values()}:
                    message = f"Customer code {code} has the same name as another customer code -- check which store is which"
                    notes.append(RowProblem(row.row_number, "note", message, row.raw))
                # The assigned rep is the agent who filed most of the
                # customer's surveys -- ~1 in 5 accounts are visited by more
                # than one agent code, but each visit keeps its own rep.
                account = Account(
                    name=row.cust_name,
                    account_type=classify_account_type(row.cust_name),
                    city="Unknown",
                    latitude=None,
                    longitude=None,
                    rep=reps_by_code[agents[code].most_common(1)[0][0]],
                )
                db.add(account)
                new_count += 1
            account.mobisoft_code = code
            by_code[code] = account
        elif account.name != row.cust_name:
            message = (
                f"Customer {code} is now spelled '{row.cust_name}' in Mobisoft; the account keeps "
                f"its name '{account.name}' -- rename it if the store's name changed"
            )
            notes.append(RowProblem(row.row_number, "note", message, row.raw))
    db.flush()
    return {code: by_code[code] for code in latest}, new_count, notes


SAME_DAY_RULES = ("max", "sum")


def same_day_invoice_rule(path: Path = COLUMN_MAP_PATH) -> str:
    """How a visit's invoices combine into its order value (AGENTS D8):
    "max" takes the largest -- the sponsor says a rep may file another
    survey on the same visit to record the updated total -- and "sum"
    adds them. Set as "same_day_invoices" in sources/mobisoft_surveys.json.
    """
    rule = json.loads(path.read_text(encoding="utf-8")).get("same_day_invoices", "max")
    if rule not in SAME_DAY_RULES:
        raise ValueError(f"same_day_invoices must be one of {SAME_DAY_RULES}, not {rule!r}")
    return rule


def is_call(survey: dict) -> bool:
    """survey: survey_values() output. A survey is all calls or all visits."""
    return all(line["contact_type"] == "call" for line in survey["lines"])


@dataclass(frozen=True)
class DayVisit:
    agent_code: str
    sale_amount: float
    is_new_pod: bool
    several_invoices: bool


def combine_day(surveys: list[dict], rule: str, assigned_code: str | None = None) -> DayVisit:
    """One account's visit surveys on one day (survey_values() output)
    combined into the one visit they describe (AGENTS D8).

    The same invoice number is often on several of the day's surveys (the
    rep re-filed it), so each invoice counts once, at its largest amount.

    A few days have surveys from two reps, usually both filing the same
    order (decision sheet A4j). The visit goes to the rep who recorded the
    day's largest order; on a tie, to whoever filed more surveys that day;
    still tied, to the account's assigned rep (assigned_code), else the
    lowest agent code.

    "sum" adds up one rep's separate invoices that day (in the real export,
    a rep's second invoice on a day is usually a small add-on order, not a
    revised total). If two reps filed different invoice numbers for the
    same day, it takes the larger rep total rather than both -- most likely
    one order logged twice. (Reps sharing invoice numbers count once
    anyway, like any re-filed invoice.)
    """
    invoices: dict[str, float] = {}
    invoice_rep: dict[str, str] = {}
    best_order: dict[str, float] = {}
    surveys_by_rep: Counter = Counter()
    for survey in surveys:
        code = survey["agent_code"]
        surveys_by_rep[code] += 1
        for line in survey["lines"]:
            if line["invoice_no"]:
                amount = line["invoice_amount"]
                invoices[line["invoice_no"]] = max(amount, invoices.get(line["invoice_no"], 0.0))
                invoice_rep.setdefault(line["invoice_no"], code)
                best_order[code] = max(amount, best_order.get(code, 0.0))
    if not invoices:
        sale_amount = 0.0
    elif rule == "max":
        sale_amount = max(invoices.values())
    else:
        totals_by_rep: Counter = Counter()
        for invoice_no, amount in invoices.items():
            totals_by_rep[invoice_rep[invoice_no]] += amount
        sale_amount = round(max(totals_by_rep.values()), 2)
    return DayVisit(
        agent_code=min(
            surveys_by_rep,
            key=lambda c: (-best_order.get(c, 0.0), -surveys_by_rep[c], c != assigned_code, c),
        ),
        sale_amount=sale_amount,
        is_new_pod=any(is_new_pod(tuple(line["incentives"])) for s in surveys for line in s["lines"]),
        several_invoices=len(invoices) > 1,
    )


def record_contacts(
    db, new_survey_ids: set[str], accounts_by_code: dict[str, Account], reps_by_code: dict[str, Rep], rule: str
) -> tuple[int, int, int]:
    """Visits and calls for the surveys stored for the first time by this
    import. A visit is one account-day: a new survey on a day that already
    has a visit recomputes that visit from all the day's stored surveys
    instead of adding a second one. Surveys held for review (changed in
    Mobisoft) keep their stored values until a person accepts them.
    Returns (visits added, visits updated, calls added).
    """
    # The app's sessions don't autoflush (app.db.base): without this, the
    # surveys reconcile() just added wouldn't be in the query below.
    db.flush()
    stored = [row.field_values for row in db.query(SourceRow).filter_by(source=IMPORT_SOURCE)]
    new = sorted((s for s in stored if s["survey_id"] in new_survey_ids), key=lambda s: s["survey_id"])

    calls_added = 0
    for survey in new:
        if is_call(survey):
            db.add(
                Call(
                    account=accounts_by_code[survey["cust_code"]],
                    rep=reps_by_code[survey["agent_code"]],
                    call_date=date.fromisoformat(survey["visit_date"]),
                    survey_id=survey["survey_id"],
                )
            )
            calls_added += 1

    surveys_by_day: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for survey in sorted(stored, key=lambda s: s["survey_id"]):
        if not is_call(survey):
            surveys_by_day[(survey["cust_code"], survey["visit_date"])].append(survey)
    existing = {(v.account_id, v.visit_date): v for v in db.query(Visit).all()}

    added = updated = 0
    for day_key in sorted({(s["cust_code"], s["visit_date"]) for s in new if not is_call(s)}):
        surveys = surveys_by_day[day_key]
        account = accounts_by_code[day_key[0]]
        day = combine_day(surveys, rule, account.rep.agent_code)
        visit_date = date.fromisoformat(day_key[1])
        visit = existing.get((account.id, visit_date))
        if visit is None:
            visit = Visit(account=account, visit_date=visit_date, dwell_minutes=None)
            db.add(visit)
            added += 1
        else:
            updated += 1
        set_visit_values(visit, day, reps_by_code)
    return added, updated, calls_added


def set_visit_values(visit: Visit, day: DayVisit, reps_by_code: dict[str, Rep]) -> None:
    visit.rep = reps_by_code[day.agent_code]
    visit.sale_amount = day.sale_amount
    visit.is_new_pod = day.is_new_pod
    visit.several_invoices = day.several_invoices


def load_sponsor_rep_assignments(path: Path) -> tuple[dict[str, str], NameIndex]:
    """Account name -> the Rep column's raw text, from the "ABCD" sheet of
    the sponsor's route workbook. Empty if the file isn't present.
    """
    if not path.exists():
        return {}, NameIndex([])
    sheet = openpyxl.load_workbook(path, read_only=True, data_only=True)["ABCD"]
    rows = sheet.iter_rows(values_only=True)
    header = [str(h).strip() if h else "" for h in next(rows)]
    name_col, rep_col = header.index("Account Name"), header.index("Rep")
    assignments: dict[str, str] = {}
    for row in rows:
        name, rep = row[name_col], row[rep_col]
        if isinstance(name, str) and name.strip() and name.strip() != "Account Name":
            assignments[name.strip()] = str(rep or "").strip()
    return assignments, NameIndex.from_names(assignments)


def reassign_inactive_rep_accounts(accounts, reps: list[Rep], sheet_path: Path) -> list[tuple[str, str]]:
    """Move accounts owned by an inactive rep to the active rep the sponsor's
    sheet names. Only an exact single rep name counts -- entries like
    "Sales Manager/Avery" or "Avery??" aren't guessed at. Returns
    (account, sheet text) for every account that still needs a decision.
    """
    assignments, index = load_sponsor_rep_assignments(sheet_path)
    active = {rep.name.lower(): rep for rep in reps if rep.is_active}
    unresolved = []
    for account in accounts:
        if account.rep.is_active:
            continue
        match = index.match(account.name)
        sheet_rep = assignments.get(match.name, "") if match.name else ""
        new_rep = active.get(sheet_rep.lower())
        if new_rep:
            account.rep = new_rep
        else:
            unresolved.append((account.name, sheet_rep))
    return unresolved


def placeholder_rep_name(code: str) -> str:
    return f"Agent {code}"


def ensure_reps(db, codes_in_file: set[str]) -> tuple[dict[str, Rep], list[str]]:
    """Every agent code -> its rep, read from the database (AGENTS D19).

    A code listed in KNOWN_REPS_JSON that isn't in the database yet gets
    that rep -- the existing rep of that name if one has no code yet (e.g.
    added by hand), otherwise a new one. Any other code the file uses
    gets a placeholder rep, "Agent 0005", with role unknown and marked
    needs_review, so its visits are imported now and follow the rep when a
    manager names them. Existing reps are never changed. Returns the map
    and the codes that got a placeholder.
    """
    reps = db.query(Rep).all()
    reps_by_code = {rep.agent_code: rep for rep in reps if rep.agent_code}
    uncoded_by_name = {rep.name: rep for rep in reps if not rep.agent_code}
    for code, known in load_known_reps().items():
        if code in reps_by_code:
            continue
        rep = uncoded_by_name.pop(known.name, None)
        if rep is None:
            rep = Rep(name=known.name, role=known.role, hire_date=None, is_active=known.is_active)
            db.add(rep)
        rep.agent_code = code
        reps_by_code[code] = rep

    new_codes = sorted(codes_in_file - set(reps_by_code))
    for code in new_codes:
        rep = Rep(
            name=placeholder_rep_name(code), role=None, hire_date=None, agent_code=code, needs_review=True
        )
        db.add(rep)
        reps_by_code[code] = rep
    db.flush()
    return reps_by_code, new_codes


def _review_note(match: NameMatch) -> str:
    if match.method == "fuzzy":
        return "matched on similar spelling -- confirm it's the same customer"
    if match.method == "ambiguous":
        return f"name fits more than one QuickBooks customer ({match.candidate} / {match.runner_up}) -- pick one"
    return "no QuickBooks customer found -- add the address manually or correct the name"


REVIEW_REASONS = {"ambiguous": "Ambiguous match", "none": "No match", "fuzzy": "Similar spelling"}


def review_items(db, matches: dict[str, NameMatch]) -> list[dict[str, str]]:
    """The review list after an import, one row per account and reason:
    every ambiguous or unmatched account (S-1.7) -- none of them merged --
    plus matches on similar spelling to confirm, and every account with no
    map location (S-1.8, reason No location), which routing leaves out.
    The same accounts the command-line import writes to its review files."""
    items = [
        {"account_name": name, "reason": REVIEW_REASONS[m.method], "detail": _review_note(m)}
        for name, m in sorted(matches.items())
        if m.method in REVIEW_REASONS
    ]
    items += [
        {"account_name": a.name, "reason": "No location", "detail": "no map location -- check the address"}
        for a in sorted(db.query(Account).filter(Account.latitude.is_(None)), key=lambda a: a.name)
    ]
    return items


def shared_map_points(accounts) -> list[list[str]]:
    """Groups of different accounts pinned to the exact same point -- at
    least one of each group is a fallback location, not the store."""
    by_point: dict[tuple[float, float], list[str]] = {}
    for a in accounts:
        if a.latitude is not None:
            by_point.setdefault((round(a.latitude, 6), round(a.longitude, 6)), []).append(a.name)
    return sorted(sorted(names) for names in by_point.values() if len(names) > 1)


@dataclass
class ImportOutcome:
    """What one run did -- the batch holds the counts that are stored; the
    rest feeds the review files and the printed summary."""

    batch: ImportBatch
    row_problems: list[RowProblem]
    new_account_count: int
    new_agent_codes: list[str]
    matches: dict[str, NameMatch]
    geocode_misses: dict[str, str]
    newly_placed: int
    geocoder_lookups: int
    unresolved_reps: list[tuple[str, str]]
    # The grade history rows this run wrote (grade_history.record_grades).
    grade_records: list[AccountGradeHistory] = field(default_factory=list)


def run_import(
    db, filename: str, content: bytes, *, geocode: bool = True, grades: bool = True, as_of: date | None = None
) -> ImportOutcome:
    """Import one Mobisoft export into db, inside db's transaction: the
    caller commits it (or rolls it back -- that's a preview). Raises
    MobisoftFileError if the file can't be read.

    geocode=False skips the map-pin lookups -- they call outside services
    and write the geocode cache, which a preview must not do.

    Afterwards every account is graded as of as_of (default today) and
    the grade changes are recorded against this import -- grades=False
    leaves that to the caller (rebuild_local puts the old grade history
    back first).
    """
    export = load_export(filename, content)
    rows, row_problems = export.rows, export.problems
    pinata_book = build_pinata_address_book(PINATA_CSV)
    qb_customers, qb_index = load_quickbooks_customers(QUICKBOOKS_CUSTOMERS_XLS)
    geocoder = GeocodeCache(GEOCODE_CACHE_CSV)

    # A survey whose values changed in Mobisoft is held for review, so its
    # new values mustn't create an account or a rep yet -- accepting the
    # change does that (survey_changes.py).
    held = held_keys(db, IMPORT_SOURCE, survey_records(rows))
    used_rows = [row for row in rows if row.survey_id not in held]
    reps_by_code, new_codes = ensure_reps(db, {row.agent_code for row in used_rows})
    # One note per new agent code, on its first row, so the import's
    # review lists the reps a manager needs to name.
    for code in new_codes:
        first = next(row for row in used_rows if row.agent_code == code)
        message = (
            f"New agent code {code} -- its visits were imported under the rep "
            f"'{placeholder_rep_name(code)}' until a manager names them"
        )
        row_problems.append(RowProblem(first.row_number, "note", message, first.raw))
    accounts_by_code, new_account_count, account_notes = ensure_accounts(db, used_rows, reps_by_code)
    row_problems += account_notes
    row_problems.sort(key=lambda p: (p.line, p.severity))
    # Every account, not only Mobisoft's -- the QuickBooks link, map pin
    # and rep reassignment below also cover accounts added by hand.
    accounts = db.query(Account).all()

    # Specification 1.2.1 -- link every account (new or existing) to its
    # QuickBooks customer, and place any account still missing a pin.
    matches: dict[str, NameMatch] = {}
    geocode_misses: dict[str, str] = {}
    newly_placed = 0
    with httpx.Client() as client:
        for account in accounts:
            match = qb_index.match(account.name)
            matches[account.name] = match
            customer = qb_customers.get(match.name) if match.name else None
            if customer:
                account.quickbooks_name = customer.name
                # A location a manager set (S-1.8) wins over QuickBooks' copy.
                if account.location_source != LocationSource.MANAGER:
                    account.street_address = customer.street or account.street_address
                    account.zip_code = customer.zip_code or account.zip_code
                    account.city = customer.city or account.city
                account.account_type = QUICKBOOKS_TYPE_TO_ACCOUNT_TYPE.get(
                    customer.customer_type, account.account_type
                )

            if account.latitude is not None or not geocode:
                continue
            queries: list[str] = []
            if customer and customer.street:
                queries = address_queries(customer.street, customer.city, customer.state, customer.zip_code)
                queries.append(
                    business_query(account.name, customer.street, customer.city, customer.state, customer.zip_code)
                )
            # The Piñata address is a fallback even when QuickBooks has
            # one: neither geocoder can place some QuickBooks spellings
            # ("2400 County Road 610") that Piñata's form does place.
            store = parse_store_key(account.name)
            if store in pinata_book:
                queries.append(pinata_book[store])
                if account.city == "Unknown":
                    account.city = city_from_address(pinata_book[store])
            for query in queries:
                coords = geocoder.geocode(query, client)
                if coords:
                    account.latitude, account.longitude = coords
                    account.location_source = LocationSource.GEOCODED
                    newly_placed += 1
                    break
            else:
                coords = None
                if customer and customer.street:
                    coords = geocoder.geocode_business(
                        account.name, customer.street, customer.city, customer.state, customer.zip_code, client
                    )
                if coords:
                    account.latitude, account.longitude = coords
                    account.location_source = LocationSource.GEOCODED
                    newly_placed += 1
                elif queries:
                    geocode_misses[account.name] = queries[0]
    if geocode:
        geocoder.save()
    unresolved_reps = reassign_inactive_rep_accounts(accounts, db.query(Rep).all(), SPONSOR_ROUTE_SHEET)
    db.flush()

    # The batch is created first so the rows it stores can point at it; it
    # lands in the same transaction as everything else, so the history can
    # never claim a run that didn't land (or miss one that did).
    rows_left_out = sum(1 for p in row_problems if p.severity == "error")
    batch = ImportBatch(
        source=IMPORT_SOURCE,
        filename=filename,
        file_sha256=hashlib.sha256(content).hexdigest(),
        rows_in_file=len(rows) + rows_left_out,
        rows_used=len(rows),
        rows_left_out=rows_left_out,
        visits_added=0,
        problems=[
            ImportRowProblem(line=p.line, severity=p.severity, message=p.message, raw_cells=p.raw_cells)
            for p in row_problems
        ],
    )
    db.add(batch)
    db.flush()

    # Every Mobisoft export is the full history (AGENTS D13): compare it
    # survey by survey with what's stored. Only surveys seen for the
    # first time add to the visits (one per account-day) and calls -- a
    # survey whose values changed in Mobisoft is held for review, and
    # one that vanished from the export is flagged rather than deleted.
    comparison = reconcile(db, IMPORT_SOURCE, batch, survey_records(rows), export.surveys_in_file)
    batch.visits_added, batch.visits_updated, batch.calls_added = record_contacts(
        db, set(comparison.new), accounts_by_code, reps_by_code, same_day_invoice_rule()
    )
    db.flush()
    grade_records = record_grades(db, as_of or datetime.now(tz=timezone.utc).date(), batch) if grades else []
    return ImportOutcome(
        batch=batch,
        row_problems=row_problems,
        new_account_count=new_account_count,
        new_agent_codes=new_codes,
        matches=matches,
        geocode_misses=geocode_misses,
        newly_placed=newly_placed,
        geocoder_lookups=geocoder.lookups,
        unresolved_reps=unresolved_reps,
        grade_records=grade_records,
    )


def import_data(grades: bool = True) -> None:
    """Import MOBISOFT_CSV from the command line and write the review CSVs.
    The upload screen uses run_import directly (app/services/mobisoft_upload.py).

    Idempotent: safe to re-run against a database that already has this
    (or earlier) data loaded -- Specification 1.1.2's measure is "import
    the same data twice and get zero duplicate records." Never wipes the
    database (no drop_all), since a real deployment may also hold manager-
    made RoutePlans and Account overrides that a destructive re-import
    would otherwise destroy.

    grades=False skips recording grades (see run_import).
    """
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        outcome = run_import(db, MOBISOFT_CSV.name, MOBISOFT_CSV.read_bytes(), grades=grades)
        db.commit()
        batch, row_problems = outcome.batch, outcome.row_problems
        geocode_misses, matches = outcome.geocode_misses, outcome.matches

        all_accounts = db.query(Account).all()

        unresolved = sorted((a for a in all_accounts if a.latitude is None), key=lambda a: a.name)
        with open(REVIEW_CSV_OUT, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["account_name", "address_tried", "note"])
            for account in unresolved:
                # S-1.8: listed with the reason "No location"; fix it on
                # Manage Accounts (type the address or drop a pin).
                if account.name in geocode_misses:
                    note = "No location: address found but the geocoder couldn't place it -- check the address"
                    writer.writerow([account.name, geocode_misses[account.name], note])
                else:
                    note = "No location: no address on file -- see account_matching_review.csv"
                    writer.writerow([account.name, "", note])
            stacked = shared_map_points(all_accounts)
            for names in stacked:
                for name in names:
                    others = ", ".join(n for n in names if n != name)
                    writer.writerow([name, "", f"on the exact same map point as {others} -- fine if they share a building, otherwise check the address"])

        # Specification 1.2.2 -- everything not matched with certainty, for a
        # person to confirm or fix. Exact and store-number matches aren't listed.
        needs_review = sorted(
            (name, m) for name, m in matches.items() if m.method in ("fuzzy", "ambiguous", "none")
        )
        with open(MATCHING_REVIEW_CSV_OUT, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["account_name", "match_type", "similarity", "quickbooks_candidate", "note"])
            for name, m in needs_review:
                writer.writerow([name, m.method, m.score, m.candidate or "", _review_note(m)])

        with open(REP_REVIEW_CSV_OUT, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["account_name", "sponsor_sheet_rep", "note"])
            for name, sheet_rep in sorted(outcome.unresolved_reps):
                note = (
                    f"sponsor sheet says '{sheet_rep}' -- pick one active rep"
                    if sheet_rep
                    else "not in the sponsor's route sheet -- assign a rep"
                )
                writer.writerow([name, sheet_rep, note])

        with open(ROW_PROBLEMS_CSV_OUT, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["line", "severity", "problem"])
            writer.writerows((p.line, p.severity, p.message) for p in row_problems)

        duplicate_pairs = find_fuzzy_duplicate_pairs(all_accounts)
        with open(DUPLICATE_REVIEW_CSV_OUT, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["account_name_a", "account_name_b", "similarity"])
            for name_a, name_b, ratio in duplicate_pairs:
                writer.writerow([name_a, name_b, ratio])

        first_graded = sum(1 for r in outcome.grade_records if r.cause == "first")
        flags = Counter(r.flag for r in outcome.grade_records if r.cause != "first")
        methods = Counter(m.method for m in matches.values())
        linked = methods["exact"] + methods["store_number"] + methods["fuzzy"]
        print(
            f"Imported {outcome.new_account_count} new accounts ({len(all_accounts)} total), "
            f"{batch.visits_added} new visits, {batch.visits_updated} updated by a new survey on the same day, "
            f"{batch.calls_added} new calls ({batch.rows_used} rows processed).\n"
            f"New agent codes, added as reps for a manager to name: {', '.join(outcome.new_agent_codes) or 'none'}.\n"
            f"Compared with stored surveys: {batch.records_new} new, {batch.records_unchanged} unchanged, "
            f"{batch.records_changed} changed (held for review), {batch.records_missing} no longer in the export.\n"
            f"Rows left out: {batch.rows_left_out}; imported with a note: {len(row_problems) - batch.rows_left_out} "
            f"(see {ROW_PROBLEMS_CSV_OUT}, and import_row_problems in the database).\n"
            f"Matched to QuickBooks: {linked} of {len(matches)} "
            f"({dict(methods)}); {len(needs_review)} listed in {MATCHING_REVIEW_CSV_OUT}.\n"
            f"Placed on the map this run: {outcome.newly_placed} ({outcome.geocoder_lookups} new geocoder lookups). "
            f"On the map now: {len(all_accounts) - len(unresolved)}; still unplaced: "
            f"{len(unresolved)}; stacked on another account's point: "
            f"{sum(len(names) for names in stacked)} (see {REVIEW_CSV_OUT}).\n"
            f"Possible duplicate account names: {len(duplicate_pairs)} (see {DUPLICATE_REVIEW_CSV_OUT}).\n"
            f"Accounts still owned by an inactive rep: {len(outcome.unresolved_reps)} (see {REP_REVIEW_CSV_OUT}).\n"
            + (
                f"Grades: {len(outcome.grade_records) - first_graded} changed ({flags['falling_fast']} falling fast, "
                f"{flags['dropped']} dropped after a watch, {flags['watching']} now watched); "
                f"{first_graded} graded for the first time."
                if grades
                else "Grades: not recorded by this run."
            )
        )
    finally:
        db.close()


if __name__ == "__main__":
    import_data()
