"""Import QuickBooks "Sales by Customer Summary" exports (Specification 1.1.1).

    python -m app.db.import_quickbooks

Run after import_mobisoft, which links each account to its QuickBooks
customer name. Reads every .xlsx in data/raw/quickbooks/ -- one file per
year, as exported by the sponsor -- into MonthlySales rows.

Each export is a title block, a header row of month labels ("Jan 2025" ...
"Dec 2025", "Total"), one row per customer, a TOTAL row, and an "Accrual
Basis ..." footer. Customers like "Total Wine #0415" also start with
"Total", so only the exact TOTAL row is skipped.

Read-only with respect to QuickBooks itself: this reads files the sponsor
exported, it never connects to or writes back to their books. Idempotent:
re-running updates amounts in place instead of duplicating months.
"""

import csv
import io
import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import openpyxl
from openpyxl.utils.exceptions import InvalidFileException

from app.db.base import Base, SessionLocal, engine
from app.db.import_mobisoft import DATA_DIR
from app.db.models import Account, MonthlySales
from app.services.account_matching import NameIndex

QUICKBOOKS_DIR = DATA_DIR / "quickbooks"
UNLINKED_CSV_OUT = DATA_DIR / "quickbooks_customers_without_2026_visits.csv"

MONTHS = {name: i for i, name in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], start=1
)}
_MONTH_LABEL_RE = re.compile(r"^([A-Z][a-z]{2})\s+(\d{4})$")
_FOOTER_PREFIXES = ("accrual basis", "cash basis")


class QuickBooksFileError(ValueError):
    """The file isn't a QuickBooks Sales by Customer Summary export."""


def parse_sales_summary(source: Path | bytes, filename: str | None = None) -> list[tuple[str, int, int, float]]:
    """(customer_name, year, month, amount) for every filled-in month cell,
    from a file on disk or an uploaded file's bytes. Blank cells mean no
    sales that month and are skipped; an explicit 0 is kept, since
    QuickBooks only shows one when something was invoiced.
    """
    label = filename or (source.name if isinstance(source, Path) else "upload")
    try:
        workbook = openpyxl.load_workbook(
            io.BytesIO(source) if isinstance(source, bytes) else source, read_only=True, data_only=True
        )
    except (zipfile.BadZipFile, InvalidFileException, KeyError, OSError) as exc:
        raise QuickBooksFileError(f"{label}: not an .xlsx workbook -- export the report from QuickBooks as Excel") from exc
    sheet = workbook.worksheets[0]
    month_columns: list[tuple[int, int, int]] | None = None
    records = []
    for row in sheet.iter_rows(values_only=True):
        if month_columns is None:
            labels = [(i, _MONTH_LABEL_RE.match(str(cell).strip())) for i, cell in enumerate(row) if cell]
            found = [(i, int(m.group(2)), MONTHS[m.group(1)]) for i, m in labels if m and m.group(1) in MONTHS]
            if found:
                month_columns = found
            continue

        name = row[0]
        if not isinstance(name, str) or not name.strip():
            continue
        name = name.strip()
        if name.upper() == "TOTAL" or name.lower().startswith(_FOOTER_PREFIXES):
            continue
        for col, year, month in month_columns:
            value = row[col] if col < len(row) else None
            if isinstance(value, (int, float)):
                records.append((name, year, month, round(float(value), 2)))

    if month_columns is None:
        raise QuickBooksFileError(f"{label}: no month header row found -- not a Sales by Customer Summary export?")
    return records


def link_customers_to_accounts(db, customer_names: set[str]) -> dict[str, Account]:
    """QuickBooks customer name -> Account. Uses the link import_mobisoft
    already recorded when there is one, and falls back to name matching
    for accounts that don't have it yet.
    """
    accounts = db.query(Account).all()
    linked = {a.quickbooks_name: a for a in accounts if a.quickbooks_name}
    by_name = {a.name: a for a in accounts}
    index = NameIndex.from_names(a.name for a in accounts if not a.quickbooks_name)
    for customer in customer_names - linked.keys():
        match = index.match(customer)
        if match.method in ("exact", "store_number"):
            linked[customer] = by_name[match.name]
    return linked


@dataclass
class SalesImport:
    """What saving one set of QuickBooks records did (or would do)."""

    years: list[int]
    customers: int
    customer_months: int
    added: int
    updated: int
    unchanged: int
    # Customers with QuickBooks history but no account in the app, biggest
    # first -- mostly ones that used to buy and aren't visited this year.
    unlinked: list[tuple[str, dict[int, float]]]


def save_sales(db, records: list[tuple[str, int, int, float]]) -> SalesImport:
    """Write the records as MonthlySales rows inside db's transaction (the
    caller commits, or rolls back for a preview). Re-saving the same file
    updates amounts in place; it never duplicates a month."""
    customer_names = {name for name, _, _, _ in records}
    accounts_by_customer = link_customers_to_accounts(db, customer_names)
    existing = {(s.customer_name, s.year, s.month): s for s in db.query(MonthlySales).all()}

    added = updated = 0
    for name, year, month, amount in records:
        account = accounts_by_customer.get(name)
        row = existing.get((name, year, month))
        if row is None:
            row = MonthlySales(account=account, customer_name=name, year=year, month=month, amount=amount)
            db.add(row)
            existing[(name, year, month)] = row
            added += 1
        elif row.amount != amount or row.account_id != (account.id if account else None):
            row.amount, row.account = amount, account
            updated += 1
    db.flush()

    totals: dict[str, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    for name, year, _, amount in records:
        totals[name][year] += amount
    unlinked = sorted(customer_names - accounts_by_customer.keys(), key=lambda n: -sum(totals[n].values()))
    return SalesImport(
        years=sorted({year for _, year, _, _ in records}),
        customers=len(customer_names),
        customer_months=len(records),
        added=added,
        updated=updated,
        unchanged=len(records) - added - updated,
        unlinked=[(name, dict(totals[name])) for name in unlinked],
    )


def import_quickbooks() -> None:
    Base.metadata.create_all(bind=engine)
    files = sorted(QUICKBOOKS_DIR.glob("*.xlsx"))
    if not files:
        print(f"No QuickBooks exports found in {QUICKBOOKS_DIR}.")
        return

    records = [record for path in files for record in parse_sales_summary(path)]

    db = SessionLocal()
    try:
        result = save_sales(db, records)
        db.commit()
        years = result.years
        with open(UNLINKED_CSV_OUT, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["quickbooks_customer", *[f"sales_{y}" for y in years], "last_year_with_sales"])
            for name, by_year in result.unlinked:
                last = max((y for y, v in by_year.items() if v > 0), default="")
                writer.writerow([name, *[round(by_year.get(y, 0.0), 2) for y in years], last])

        print(
            f"Read {len(files)} QuickBooks exports ({years[0]}-{years[-1]}): {result.customer_months} "
            f"customer-months, {result.customers} customers.\n"
            f"Added {result.added}, updated {result.updated} monthly sales rows.\n"
            f"Linked to a Mobisoft account: {result.customers - len(result.unlinked)} customers; "
            f"{len(result.unlinked)} with no 2026 visits listed in {UNLINKED_CSV_OUT}."
        )
    finally:
        db.close()


if __name__ == "__main__":
    import_quickbooks()
