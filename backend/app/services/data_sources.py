"""Pluggable sources for prospect candidates.

This exists because the real answer to "where does prospect data come
from" kept shifting over the course of this project: synthetic
placeholder data first (app/db/seed.py), then Florida's public ABT
license feed once we confirmed it's real and free, and -- realistically,
given QuickBooks/Mobisoft API access is still unresolved -- probably a
file Keel hands over directly at some point (an export from whatever
system they use). Hardcoding any one of these means a code change every
time the answer changes again. A DataSource row + an importer per `kind`
lets the team add/remove sources from the dashboard instead.

Two kinds today:

- FLORIDA_ABT: the state's public "Retail Alcoholic Beverage Licenses"
  extract (see FLORIDA_ABT_URL below) -- confirmed real, free, updated
  daily, ~50k rows statewide. Filtered to counties near the sponsor
  and to license series relevant to Keel Farms' market
  before geocoding anything, since geocoding every statewide row would
  be enormously wasteful. Series codes and county numbers are Florida's
  own official codes (see the constants below for sourcing), not a
  guess.
- CSV_UPLOAD: a fixed, documented schema (see _import_csv_upload) for
  whatever list the team has on hand -- a Keel-provided export reshaped
  to fit, or a one-off list. Deliberately not a general column-mapping
  importer; that's a bigger feature than this prototype needs yet.

Both dedup on `external_ref` (the state license number, or a hash of the
row for a CSV upload) so refreshing a source repeatedly updates/skips
records already seen instead of creating duplicates.
"""

import csv
import hashlib
import io
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import import_route_snapshot
from app.db.base import Base
from app.db.import_prospects import within_reach
from app.db.models import Account, AccountType, DataSource, DataSourceKind, Prospect
from app.services.geocoding import geocode_address
from app.services.grading import grade_all_accounts

FLORIDA_ABT_URL = "https://www2.myfloridalicense.com/sto/file_download/extracts/bd4006lic.csv"
FLORIDA_ABT_TIMEOUT_SECONDS = 30.0

# Confirmed against the Florida Dept. of Revenue's official county number
# map (floridarevenue.com/property/Documents/CountyNumberMap.pdf): every
# county within (or overlapping) the sponsor's ~50mi radius of Plant City,
# used as a coarse pre-filter so the importer doesn't geocode all ~50k
# statewide rows -- only ones in a plausible county even get considered.
# The real cut (import_prospects.within_reach: prospect_radius_miles, or out
# to service_radius_miles near an A/B account, all in routing_policy.json)
# still happens by haversine distance after geocoding.
FLORIDA_ABT_NEARBY_COUNTY_CODES = {
    "39",  # Hillsborough (Plant City, Tampa)
    "63",  # Polk (Lakeland, Winter Haven)
    "61",  # Pasco
    "62",  # Pinellas
    "51",  # Manatee
    "35",  # Hardee
    "70",  # Sumter
    "37",  # Hernando
    "38",  # Highlands
    "68",  # Sarasota
}

# Confirmed against the state's own license-type reference
# (myfloridalicense.com/abt/rules_statutes/license_types.pdf): "Series"
# codes for off-premises package sales and on-premises consumption
# licenses, mapped to this project's AccountType. On-premises codes
# (*COP) cover both restaurants and bars indiscriminately -- the file
# doesn't distinguish them -- so they default to "restaurant" as the
# more common case; that's a known simplification, not a data error.
FLORIDA_ABT_SERIES_TO_ACCOUNT_TYPE: dict[str, AccountType] = {
    "2APS": AccountType.GROCERY,  # beer & wine package sales (off-premises)
    "3PS": AccountType.LIQUOR_STORE,  # full liquor package sales (quota)
    "3DPS": AccountType.LIQUOR_STORE,
    "3CPS": AccountType.LIQUOR_STORE,
    "3BPS": AccountType.LIQUOR_STORE,
    "2COP": AccountType.BAR,  # beer & wine, on-premises only
    "4COP": AccountType.RESTAURANT,  # full liquor, on-premises (quota)
    "5COP": AccountType.RESTAURANT,
    "6COP": AccountType.RESTAURANT,
    "7COP": AccountType.RESTAURANT,
    "8COP": AccountType.RESTAURANT,
}

# Confirmed via the state's public-records layout page: Primary/Secondary
# Status "20" = "Current"/"Active". Expired or inactive licenses aren't
# useful sales prospects.
FLORIDA_ABT_ACTIVE_STATUS_CODE = "20"

# Nominatim's usage policy caps free use at ~1 req/sec (see
# geocoding.py) -- capping how many *new* records one refresh geocodes
# keeps a manual "Refresh" click fast enough to wait on, matching the
# sponsor's own periodic (not real-time) workflow. Already-seen records
# (by external_ref) don't count against this, so repeated refreshes
# clear a backlog a batch at a time.
MAX_NEW_RECORDS_PER_REFRESH = 25

CSV_UPLOAD_REQUIRED_COLUMNS = {"name", "account_type", "city"}


def refresh_data_source(
    db: Session,
    source: DataSource,
    client: httpx.Client | None = None,
    approve: bool = False,
) -> dict:
    """Runs the importer for `source.kind`, records the outcome on the
    source itself (last_refreshed_at/status/message), and returns the
    same stats as a dict for the API response.
    """
    try:
        if source.kind == DataSourceKind.FLORIDA_ABT:
            stats = _import_florida_abt(db, source, client=client)
        elif source.kind == DataSourceKind.CSV_UPLOAD:
            if source.uploaded_content and import_route_snapshot.is_route_sheet_content(source.uploaded_content):
                stats = _import_route_csv_upload(db, source, approve=approve)
            else:
                stats = _import_csv_upload(db, source)
        else:
            raise ValueError(f"Unknown data source kind: {source.kind}")

        if stats.get("requires_approval"):
            source.last_refresh_status = "review_required"
            warnings = stats.get("warnings", [])
            source.last_refresh_message = "Manager review required:"
            if warnings:
                source.last_refresh_message += "\n- " + "\n- ".join(warnings)
        else:
            source.last_refresh_status = "success"
            if stats.get("route_sheet"):
                source.last_refresh_message = f"Imported route sheet: {stats['created']} account(s) created."
            else:
                source.last_refresh_message = (
                    f"Added {stats['created']} new prospect(s), skipped {stats['skipped']} already-seen record(s)."
                )
                if "out_of_reach" in stats:
                    source.last_refresh_message += (
                        f" Left out {stats['out_of_reach']} outside the prospect reach, "
                        f"{stats['ineligible']} inactive or ineligible, "
                        f"{stats['unplaced']} the geocoder couldn't place."
                    )
            details = stats.get("warnings") or stats.get("errors")
            if details:
                source.last_refresh_message += "\nWarnings:\n- " + "\n- ".join(details)
    except Exception as exc:  # noqa: BLE001 -- surfaced to the dashboard, not swallowed
        stats = {"created": 0, "skipped": 0, "errors": [str(exc)]}
        source.last_refresh_status = "error"
        source.last_refresh_message = str(exc)

    source.last_refreshed_at = datetime.now(tz=timezone.utc)
    db.commit()
    return stats


def _import_route_csv_upload(db: Session, source: DataSource, approve: bool = False) -> dict:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "route-upload.csv"
        path.write_text(source.uploaded_content or "", encoding="utf-8-sig")
        report = import_route_snapshot.inspect_snapshot(path)
        if report["missing_columns"]:
            return {
                "created": 0,
                "skipped": 0,
                "errors": [],
                "warnings": report["issues"],
                "requires_approval": True,
                "route_sheet": True,
            }
        preview = import_route_snapshot.preview_snapshot(path, db)
        preview_warnings = list(report["issues"])
        preview_warnings.extend(preview["summary_lines"])
        preview_warnings.extend(preview["review_items"])
        if not approve:
            return {
                "created": 0,
                "skipped": 0,
                "errors": [],
                "warnings": preview_warnings,
                "change_summary": preview,
                "requires_approval": True,
                "route_sheet": True,
            }

        Base.metadata.create_all(bind=db.get_bind())
        review_path = Path(directory) / "import-review.csv"
        result = dict(import_route_snapshot.import_snapshot(path, db, review_path=review_path))
        warnings: list[str] = []
        if review_path.exists():
            with review_path.open(encoding="utf-8", newline="") as handle:
                review_items = list(csv.DictReader(handle))
            warnings.extend(
                f"{item['account_name']}: {item['field']} = {item['value']} ({item['note']})"
                for item in review_items
            )
        return {
            "created": result["created"],
            "skipped": 0,
            "errors": [],
            "warnings": warnings,
            "requires_approval": False,
            "route_sheet": True,
        }


def _existing_external_refs(db: Session, source_id: int) -> set[str]:
    rows = db.execute(select(Prospect.external_ref).where(Prospect.source_id == source_id)).scalars().all()
    return {r for r in rows if r is not None}


def _stored_license_numbers(db: Session) -> set[str]:
    """Every license number already stored as a prospect, by either import
    path (DR-8): license_number for the command-line importer
    (app/db/import_prospects.py), external_ref for any Florida-ABT source."""
    numbers = db.execute(select(Prospect.license_number).where(Prospect.license_number.is_not(None))).scalars()
    refs = db.execute(
        select(Prospect.external_ref)
        .join(DataSource, Prospect.source_id == DataSource.id)
        .where(DataSource.kind == DataSourceKind.FLORIDA_ABT, Prospect.external_ref.is_not(None))
    ).scalars()
    return set(numbers) | set(refs)


def _import_florida_abt(db: Session, source: DataSource, client: httpx.Client | None = None) -> dict:
    # One client for both the CSV download and every geocode_address call
    # below, same "reuse a shared client" pattern as distance.py/
    # routing.py elsewhere in this codebase -- if the caller didn't
    # provide one (e.g. a direct call, not through generate_routes-style
    # batching), open one just for this refresh.
    if client is not None:
        return _run_florida_abt_import(db, source, client)
    with httpx.Client(timeout=FLORIDA_ABT_TIMEOUT_SECONDS) as owned_client:
        return _run_florida_abt_import(db, source, owned_client)


def _run_florida_abt_import(db: Session, source: DataSource, client: httpx.Client) -> dict:
    response = client.get(FLORIDA_ABT_URL)
    response.raise_for_status()
    # Florida's extract is latin-1, not UTF-8 (confirmed against the real
    # file -- it contains characters like accented names that aren't
    # valid UTF-8).
    text = response.content.decode("latin-1")

    reader = csv.DictReader(io.StringIO(text))
    # A license the command-line importer already stored counts as seen
    # too, so the same business isn't stored twice.
    seen_refs = _existing_external_refs(db, source.id) | _stored_license_numbers(db)
    created = 0
    skipped = 0
    # Rejection totals (TC-1.9.1): `skipped` counts licenses already stored
    # or repeated in the file; these count the rest of the rows left out.
    out_of_reach = 0
    ineligible = 0
    unplaced = 0

    # Same reach as the command-line importer (S-1.9): A/B accounts extend it
    # past prospect_radius_miles for prospects a rep already drives past.
    grades = grade_all_accounts(db, datetime.now(tz=timezone.utc).date())
    strong_points = [
        (a.latitude, a.longitude)
        for a in db.execute(select(Account)).scalars().all()
        if a.latitude is not None and a.longitude is not None and grades[a.id].grade in {"A", "B"}
    ]

    for row in reader:
        if created >= MAX_NEW_RECORDS_PER_REFRESH:
            break

        license_number = row.get("License Number", "").strip()
        if not license_number:
            ineligible += 1
            continue
        if license_number in seen_refs:
            skipped += 1
            continue

        if row.get("Location County", "").strip() not in FLORIDA_ABT_NEARBY_COUNTY_CODES:
            out_of_reach += 1
            continue
        if row.get("Primary Status", "").strip() != FLORIDA_ABT_ACTIVE_STATUS_CODE:
            ineligible += 1
            continue
        series = row.get("Series", "").strip()
        account_type = FLORIDA_ABT_SERIES_TO_ACCOUNT_TYPE.get(series)
        if account_type is None:
            ineligible += 1
            continue

        name = (row.get("DBA") or row.get("Owner Name") or "").strip()
        address = row.get("Location Address 1", "").strip()
        city = row.get("Location City", "").strip()
        if not name or not address or not city:
            ineligible += 1
            continue

        coords = geocode_address(address, city, client=client)
        if coords is None:
            unplaced += 1
            continue
        lat, lon = coords

        if not within_reach((lat, lon), strong_points):
            out_of_reach += 1
            continue

        # The same license attributes the command-line importer stores.
        street = ", ".join(
            part.strip() for part in (address, row.get("Location Address 2", "")) if part.strip()
        )
        db.add(
            Prospect(
                name=name,
                account_type=account_type,
                city=city,
                latitude=lat,
                longitude=lon,
                street_address=street.title(),
                zip_code=row.get("Location ZIP", "").strip()[:5] or None,
                license_number=license_number,
                license_series=series,
                source_id=source.id,
                external_ref=license_number,
            )
        )
        seen_refs.add(license_number)
        created += 1

    db.flush()
    return {
        "created": created,
        "skipped": skipped,
        "out_of_reach": out_of_reach,
        "ineligible": ineligible,
        "unplaced": unplaced,
        "errors": [],
    }


def _import_csv_upload(db: Session, source: DataSource) -> dict:
    """Fixed schema, documented for whoever prepares the file: required
    columns `name`, `account_type` (one of liquor_store/restaurant/
    grocery/bar), `city`, and either `latitude`+`longitude` or `address`
    (geocoded). An optional `external_id` column gives stable dedup
    across repeated uploads of an updated version of the same list;
    without one, a hash of name+city stands in for it.
    """
    if not source.uploaded_content:
        return {"created": 0, "skipped": 0, "errors": ["No file has been uploaded for this source yet."]}

    reader = csv.DictReader(io.StringIO(source.uploaded_content))
    if reader.fieldnames is None or not CSV_UPLOAD_REQUIRED_COLUMNS.issubset(set(reader.fieldnames)):
        missing = CSV_UPLOAD_REQUIRED_COLUMNS - set(reader.fieldnames or [])
        return {"created": 0, "skipped": 0, "errors": [f"CSV is missing required column(s): {sorted(missing)}"]}

    seen_refs = _existing_external_refs(db, source.id)
    created = 0
    skipped = 0
    errors: list[str] = []

    for row in reader:
        name = (row.get("name") or "").strip()
        city = (row.get("city") or "").strip()
        account_type_raw = (row.get("account_type") or "").strip().lower()

        external_ref = (row.get("external_id") or "").strip() or hashlib.sha256(
            f"{name}|{city}".encode()
        ).hexdigest()
        if external_ref in seen_refs:
            skipped += 1
            continue

        try:
            account_type = AccountType(account_type_raw)
        except ValueError:
            errors.append(f"Skipped {name or '(unnamed row)'}: invalid account_type '{account_type_raw}'.")
            continue

        if not name or not city:
            errors.append("Skipped a row missing name or city.")
            continue

        lat_raw, lon_raw = (row.get("latitude") or "").strip(), (row.get("longitude") or "").strip()
        if lat_raw and lon_raw:
            try:
                lat, lon = float(lat_raw), float(lon_raw)
            except ValueError:
                errors.append(f"Skipped {name}: latitude/longitude not numeric.")
                continue
        elif row.get("address"):
            coords = geocode_address(row["address"].strip(), city)
            if coords is None:
                errors.append(f"Skipped {name}: could not geocode address.")
                continue
            lat, lon = coords
        else:
            errors.append(f"Skipped {name}: no latitude/longitude or address provided.")
            continue

        db.add(
            Prospect(
                name=name,
                account_type=account_type,
                city=city,
                latitude=lat,
                longitude=lon,
                source_id=source.id,
                external_ref=external_ref,
            )
        )
        seen_refs.add(external_ref)
        created += 1

    db.flush()
    return {"created": created, "skipped": skipped, "errors": errors}
