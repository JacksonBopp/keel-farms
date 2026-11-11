"""Apply the sponsor's manual route-optimization CSV to the local database.

Usage::

    python -m app.db.import_route_snapshot "path\to\2026 Route Optimization.xlsx - ABCD.csv"

The export is an account snapshot, not transaction-level history.  It safely
updates account addresses and unambiguous rep assignments, and keeps the
sheet's grade, action, suggested frequency and totals as a dated snapshot
(RouteSnapshot) -- history only: grades and visit frequencies come from the
account's visits (AGENTS D24), and the sheet's frequency is never written as
a manager's pinned interval.  The preview lists the accounts the sheet
grades differently, for a manager to look at once.  It does not invent dated
Visit rows from totals.  Rows that cannot be matched or assigned with
confidence are written to a review CSV beside the input file.
"""

import argparse
import csv
import io
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.db.base import Base, SessionLocal, engine
from app.db.import_mobisoft import classify_account_type
from app.db.models import Account, LocationSource, Rep, RepRole, RouteSnapshot
from app.services.account_matching import NameIndex
from app.services.grading import GRADE_ORDER, TBD, grade_all_accounts

REQUIRED_COLUMNS = {
    "Account Name",
    "Address",
    "Suggested Service Frequency",
    "Rep",
}

COLUMN_ALIASES = {
    "account name": "Account Name",
    "account": "Account Name",
    "customer name": "Account Name",
    "customer": "Account Name",
    "address": "Address",
    "customer address": "Address",
    "total sales": "Total Sales ($)",
    "total sales $": "Total Sales ($)",
    "sales visits": "Sales Visits",
    "total visits": "Total Visits",
    "sales per visit": "Sales Per Visit",
    "sales frequency per month": "Sales Frequency (per month)",
    "sale percent per visit": "Sale percent per visit",
    "sales percent per visit": "Sale percent per visit",
    "class": "Class",
    "grade": "Class",
    "suggested service frequency": "Suggested Service Frequency",
    "service frequency": "Suggested Service Frequency",
    "route priority": "Route Priority",
    "priority": "Route Priority",
    "action": "Action",
    "rep": "Rep",
    "representative": "Rep",
    "notes": "Notes",
}

ZIP_RE = re.compile(r"\b\d{5}(?:-\d{4})?\b")


def _clean(value: str | None) -> str:
    return (value or "").strip()


def _header_token(value: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", (value or "").lower())).strip()


def _canonical_header(value: str | None) -> str | None:
    token = _header_token(value)
    return COLUMN_ALIASES.get(token)


def is_route_sheet_content(content: str) -> bool:
    reader = csv.DictReader(io.StringIO(content))
    mapped = {_canonical_header(header) for header in reader.fieldnames or []}
    return {"Account Name", "Address"}.issubset(mapped)


def inspect_snapshot(path: Path) -> dict[str, Any]:
    """Describe format drift without touching the database."""
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        raw_headers = [header or "" for header in reader.fieldnames or []]
        mapped_headers = [_canonical_header(header) for header in raw_headers]
        rows = sum(1 for _ in reader)

    missing = sorted(REQUIRED_COLUMNS - {header for header in mapped_headers if header})
    unknown = [header for header, mapped in zip(raw_headers, mapped_headers) if not mapped]
    renamed = [
        {"received": raw, "recognized_as": mapped}
        for raw, mapped in zip(raw_headers, mapped_headers)
        if mapped and _clean(raw) != mapped
    ]
    duplicates = sorted(
        {header for header in mapped_headers if header and mapped_headers.count(header) > 1}
    )
    issues: list[str] = []
    if missing:
        issues.append(f"Missing required column(s): {', '.join(missing)}")
    if unknown:
        issues.append(f"Unrecognized column(s): {', '.join(unknown)}")
    if renamed:
        issues.append("Recognized renamed column(s): " + ", ".join(
            f"{item['received']} -> {item['recognized_as']}" for item in renamed
        ))
    if duplicates:
        issues.append(f"Duplicate mapped column(s): {', '.join(duplicates)}")

    return {
        "path": str(path),
        "rows": rows,
        "headers": raw_headers,
        "missing_columns": missing,
        "unknown_columns": unknown,
        "renamed_columns": renamed,
        "duplicate_columns": duplicates,
        "issues": issues,
        "requires_approval": bool(issues),
        "is_route_sheet": {"Account Name", "Address"}.issubset(
            {header for header in mapped_headers if header}
        ),
    }


def _number(value: str | None) -> float:
    cleaned = _clean(value).replace("$", "").replace(",", "").replace("%", "")
    if not cleaned or cleaned.startswith("#"):
        return 0.0
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def _integer(value: str | None) -> int | None:
    cleaned = _clean(value).replace(",", "")
    if not cleaned or cleaned.startswith("#"):
        return None
    try:
        return int(float(cleaned))
    except ValueError:
        return None


def _city_from_address(address: str) -> str:
    text = _clean(address)
    parts = [part.strip() for part in text.split(",") if part.strip()]
    if len(parts) >= 2:
        candidate = parts[-2]
        if candidate.upper() not in {"FL", "FLORIDA"} and not ZIP_RE.fullmatch(candidate):
            return candidate
    known_cities = (
        "Plant City", "Riverview", "Lakeland", "Valrico", "Brandon", "Tampa",
        "Dover", "Seffner", "Bartow", "Mulberry", "Wesley Chapel", "Kissimmee",
    )
    lowered = text.lower()
    return next((city for city in known_cities if city.lower() in lowered), "Unknown")


def _rep_by_exact_name(reps: list[Rep], value: str) -> Rep | None:
    """The one active rep whose name is exactly this entry, ignoring case and
    spacing -- the names a manager keeps on the Reps screen. Mixed or unsure
    entries ("Sales Manager/Avery", "Avery??") match nobody: never a guess."""
    normalized = _clean(value).lower()
    if not normalized:
        return None
    matches = [rep for rep in reps if rep.is_active and _clean(rep.name).lower() == normalized]
    return matches[0] if len(matches) == 1 else None


def _ensure_reps(db: Session) -> tuple[list[Rep], Rep]:
    """Every rep, plus the "Unassigned" rep that accounts the sheet adds go
    to when its Rep entry names nobody. Reps aren't created from the sheet:
    they come from the Mobisoft import and the Reps screen."""
    reps = db.query(Rep).all()
    unassigned = next((rep for rep in reps if rep.name.strip().lower() == "unassigned"), None)
    if unassigned is None:
        unassigned = Rep(name="Unassigned", role=RepRole.ROUTE_PEDAL, hire_date=None)
        db.add(unassigned)
        db.flush()
        reps.append(unassigned)
    return reps, unassigned


def _review_path(source: Path) -> Path:
    return source.with_name(f"{source.stem}.import-review.csv")


def load_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        mapping = {column: _canonical_header(column) for column in reader.fieldnames or []}
        columns = {column for column in mapping.values() if column}
        missing = REQUIRED_COLUMNS - columns
        if missing:
            raise ValueError(f"Missing required column(s): {sorted(missing)}")
        return [
            {canonical: value or "" for key, value in row.items() if (canonical := mapping.get(key))}
            for row in reader
        ]


def preview_snapshot(path: Path, db: Session) -> dict[str, Any]:
    """Summarize route-sheet changes without writing accounts or snapshots."""
    rows = load_rows(path)
    accounts = db.query(Account).all()
    reps = db.query(Rep).all()
    account_index = NameIndex.from_names(account.name for account in accounts)
    accounts_by_name = {account.name: account for account in accounts}
    new_accounts = matched_accounts = changed_accounts = 0
    # The sheet's grades are compared once, here, for a manager to look at;
    # importing it never changes a grade (they come from visits -- D24).
    grades = grade_all_accounts(db, datetime.now(tz=timezone.utc).date())
    grade_differences: list[str] = []
    review_items: list[str] = []
    new_account_details: list[str] = []
    changed_account_details: list[str] = []
    samples: list[str] = []

    for row in rows:
        source_name = _clean(row.get("Account Name"))
        match = account_index.match(source_name)
        account = accounts_by_name.get(match.name) if match.name else None
        if account is None:
            if match.method == "none":
                new_accounts += 1
                details = [
                    f"address: {_clean(row.get('Address'))}",
                    f"rep: {_clean(row.get('Rep'))}",
                    f"frequency: {_clean(row.get('Suggested Service Frequency'))}",
                ]
                if _clean(row.get("Class")):
                    details.append(f"grade: {_clean(row.get('Class'))}")
                if _clean(row.get("Action")):
                    details.append(f"action: {_clean(row.get('Action'))}")
                new_account_details.append(f"{source_name}: " + "; ".join(item for item in details if not item.endswith(": ")))
                if len(samples) < 12:
                    samples.append(f"Add account: {source_name}")
            else:
                review_items.append(f"{source_name}: confirm {match.method} match to {match.candidate or 'an existing account'}")
            continue

        matched_accounts += 1
        fields: list[str] = []
        field_details: list[str] = []
        address = _clean(row.get("Address"))
        if address and account.street_address != address:
            fields.append("address")
            field_details.append(f"address: {account.street_address or 'blank'} -> {address}")
        rep = _rep_by_exact_name(reps, row.get("Rep", ""))
        if rep is not None and account.rep_id != rep.id:
            fields.append("rep")
            field_details.append(f"rep: {account.rep.name if account.rep else 'blank'} -> {rep.name}")
        sheet_grade = _clean(row.get("Class"))[:1] or None
        current = grades.get(account.id)
        if sheet_grade in GRADE_ORDER and current is not None and current.grade != sheet_grade:
            app_grade = "a new account (TBD)" if current.grade == TBD else current.grade
            grade_differences.append(f"{source_name}: sheet says {sheet_grade}, the app has {app_grade} -- {current.reason}")
        snapshot = account.route_snapshot
        if snapshot is None or any(
            current != incoming
            for current, incoming in (
                (snapshot.total_sales if snapshot else None, _number(row.get("Total Sales ($)"))),
                (snapshot.total_visits if snapshot else None, _integer(row.get("Total Visits")) or 0),
                (snapshot.source_grade if snapshot else None, _clean(row.get("Class"))[:1] or None),
                (snapshot.source_action if snapshot else None, _clean(row.get("Action")) or None),
            )
        ):
            fields.append("route metrics")
            field_details.append(
                "route metrics: "
                f"grade {_clean(row.get('Class')) or 'blank'}, "
                f"action {_clean(row.get('Action')) or 'blank'}, "
                f"total sales {_clean(row.get('Total Sales ($)')) or '0'}, "
                f"total visits {_clean(row.get('Total Visits')) or '0'}"
            )
        if fields:
            changed_accounts += 1
            changed_account_details.append(f"{source_name}: " + "; ".join(field_details or fields))
            if len(samples) < 12:
                samples.append(f"Update {source_name}: {', '.join(fields)}")

    summary_lines = [
        f"{new_accounts} new account(s) would be added.",
        f"{changed_accounts} existing account(s) would be updated.",
        f"{matched_accounts} existing account(s) were matched.",
    ]
    if review_items:
        summary_lines.append(f"{len(review_items)} item(s) need manual review.")
    if grade_differences:
        summary_lines.append(
            f"{len(grade_differences)} account(s) are graded differently in the sheet than in the app "
            "(shown for review; grades come from visits)."
        )
    if samples:
        summary_lines.append("Examples: " + " | ".join(samples))

    return {
        "new_accounts": new_accounts,
        "changed_accounts": changed_accounts,
        "matched_accounts": matched_accounts,
        "review_items": review_items,
        "grade_differences": grade_differences,
        "new_account_details": new_account_details,
        "changed_account_details": changed_account_details,
        "summary_lines": summary_lines,
    }


def _format_review_path(source: Path) -> Path:
    return source.with_name(f"{source.stem}.format-review.txt")


def _write_format_review(path: Path, report: dict[str, Any]) -> Path:
    output = _format_review_path(path)
    lines = [
        "Route-sheet format review required",
        f"Source: {path}",
        f"Rows detected: {report['rows']}",
        "",
        *report["issues"],
        "",
        "No database changes were made.",
        "After the manager confirms the recognized mapping, rerun with --approve.",
    ]
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output


def import_snapshot(path: Path, db: Session, review_path: Path | None = None) -> dict[str, int | str]:
    rows = load_rows(path)
    accounts = db.query(Account).all()
    reps, unassigned = _ensure_reps(db)
    account_index = NameIndex.from_names(account.name for account in accounts)
    accounts_by_name = {account.name: account for account in accounts}

    review: list[list[str]] = []
    matched = created = updated = 0
    rep_updates = 0

    for row in rows:
        source_name = _clean(row.get("Account Name"))
        match = account_index.match(source_name)
        account = accounts_by_name.get(match.name) if match.name else None
        if account is None and match.method == "none":
            account = Account(
                name=source_name,
                account_type=classify_account_type(source_name),
                city=_city_from_address(row.get("Address", "")),
                rep=_rep_by_exact_name(reps, row.get("Rep", "")) or unassigned,
            )
            db.add(account)
            db.flush()
            accounts_by_name[source_name] = account
            account_index = NameIndex.from_names(accounts_by_name)
            created += 1
        elif account is None or match.method not in {"exact", "store_number"}:
            review.append([source_name, "account", match.method, match.candidate or "", "Confirm account match"])
            continue

        matched += 1
        address = _clean(row.get("Address"))
        # A location a manager set (S-1.8) wins over the sheet's address.
        if address and account.street_address != address and account.location_source != LocationSource.MANAGER:
            account.street_address = address
            zip_match = ZIP_RE.search(address)
            if zip_match:
                account.zip_code = zip_match.group(0)
            updated += 1
        if account.city == "Unknown" and address:
            account.city = _city_from_address(address)

        source_rep = _clean(row.get("Rep"))
        rep = _rep_by_exact_name(reps, source_rep)
        if source_rep and rep is None:
            review.append([source_name, "rep", source_rep, "", "Rep entry is ambiguous or not loaded"])
        elif rep is not None and account.rep_id != rep.id:
            account.rep = rep
            rep_updates += 1
            updated += 1

        # Kept on the snapshot as history, never as the account's pinned
        # interval: visit frequency follows the grade (AGENTS D24).
        frequency = _clean(row.get("Suggested Service Frequency"))

        snapshot = db.query(RouteSnapshot).filter_by(account_id=account.id).one_or_none()
        if snapshot is None:
            snapshot = RouteSnapshot(account=account, source_file=path.name)
            db.add(snapshot)
        snapshot.source_file = path.name
        # When these values were taken from the sheet -- shown with its grade.
        snapshot.imported_at = datetime.now(tz=timezone.utc)
        snapshot.total_sales = _number(row.get("Total Sales ($)"))
        snapshot.sales_visits = _integer(row.get("Sales Visits")) or 0
        snapshot.total_visits = _integer(row.get("Total Visits")) or 0
        snapshot.sales_per_visit = _number(row.get("Sales Per Visit"))
        snapshot.sales_frequency_per_month = _number(row.get("Sales Frequency (per month)"))
        snapshot.sale_percent_per_visit = _number(row.get("Sale percent per visit")) / 100
        snapshot.source_grade = _clean(row.get("Class"))[:1] or None
        snapshot.source_service_frequency = frequency or None
        snapshot.route_priority = _integer(row.get("Route Priority"))
        snapshot.source_action = _clean(row.get("Action")) or None
        snapshot.notes = _clean(row.get("Notes")) or None

    db.commit()

    output = review_path or _review_path(path)
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["account_name", "field", "value", "candidate", "note"])
        writer.writerows(review)

    return {
        "rows": len(rows),
        "matched": matched,
        "created": created,
        "updated": updated,
        "rep_updates": rep_updates,
        "review_rows": len(review),
        "review_file": str(output),
    }


def main(path: Path, approve: bool = False, check_only: bool = False) -> int:
    report = inspect_snapshot(path)
    if report["issues"]:
        review_path = _write_format_review(path, report)
        print("Manager review required before importing this route sheet.")
        for issue in report["issues"]:
            print(f"- {issue}")
        print(f"Review: {review_path}")
        if check_only:
            return 0
        if report["missing_columns"]:
            print("Import stopped because a required column is missing.")
            return 2
    elif check_only:
        print(f"Format check passed: {report['rows']} rows and the expected columns were found.")
        return 0

    if not approve:
        print("Manager approval is required before importing this route sheet.")
        print("No database changes were made. Rerun with --approve after manager confirmation.")
        return 2

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        result = import_snapshot(path, db)
    finally:
        db.close()
    print(
        f"Processed {result['rows']} rows: matched {result['matched']}, created {result['created']}, "
        f"updated {result['updated']} ({result['rep_updates']} reps)."
    )
    print(f"Review rows: {result['review_rows']} -> {result['review_file']}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("path", type=Path, help="CSV exported from the route optimization workbook")
    parser.add_argument(
        "--approve",
        action="store_true",
        help="Apply a recognized format change after manager review",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check the file format without changing the database",
    )
    args = parser.parse_args()
    raise SystemExit(main(args.path, approve=args.approve, check_only=args.check))
