"""Import QuickBooks "Sales by Customer Summary" exports (Specification 1.1.1).

    python -m app.db.import_quickbooks

Run after import_mobisoft, which links each account to its QuickBooks
customer name. Reads every .xlsx in data/raw/quickbooks/ -- one file per
year, as exported by the sponsor -- into MonthlySales rows.

Each export is a title block, a header row of month labels ("Jan 2025" ...
"Dec 2025", "Total"), one row per customer, a TOTAL row, and an "Accrual
Basis ..." footer. Customers like "Total Wine #0901" also start with
"Total", so only the exact TOTAL row is skipped.

Read-only with respect to QuickBooks itself: this reads files the sponsor
exported, it never connects to or writes back to their books. Idempotent:
re-running updates amounts in place instead of duplicating months.
"""

import csv
import re
from collections import defaultdict
from pathlib import Path

import openpyxl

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


def parse_sales_summary(path: Path) -> list[tuple[str, int, int, float]]:
    """(customer_name, year, month, amount) for every filled-in month cell.
    Blank cells mean no sales that month and are skipped; an explicit 0 is
    kept, since QuickBooks only shows one when something was invoiced.
    """
    sheet = openpyxl.load_workbook(path, read_only=True, data_only=True).worksheets[0]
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
        raise ValueError(f"{path.name}: no month header row found -- not a Sales by Customer Summary export?")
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


def import_quickbooks() -> None:
    Base.metadata.create_all(bind=engine)
    files = sorted(QUICKBOOKS_DIR.glob("*.xlsx"))
    if not files:
        print(f"No QuickBooks exports found in {QUICKBOOKS_DIR}.")
        return

    records = [record for path in files for record in parse_sales_summary(path)]
    customer_names = {name for name, _, _, _ in records}

    db = SessionLocal()
    try:
        accounts_by_customer = link_customers_to_accounts(db, customer_names)
        existing = {(s.customer_name, s.year, s.month): s for s in db.query(MonthlySales).all()}

        added = updated = 0
        for name, year, month, amount in records:
            account = accounts_by_customer.get(name)
            row = existing.get((name, year, month))
            if row is None:
                db.add(MonthlySales(account=account, customer_name=name, year=year, month=month, amount=amount))
                added += 1
            elif row.amount != amount or row.account_id != (account.id if account else None):
                row.amount, row.account = amount, account
                updated += 1
        db.commit()

        # Customers with QuickBooks history but no 2026 Mobisoft account --
        # mostly ones that used to buy and haven't been visited this year.
        totals: dict[str, dict[int, float]] = defaultdict(lambda: defaultdict(float))
        for name, year, _, amount in records:
            totals[name][year] += amount
        years = sorted({year for _, year, _, _ in records})
        unlinked = sorted(customer_names - accounts_by_customer.keys(), key=lambda n: -sum(totals[n].values()))
        with open(UNLINKED_CSV_OUT, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["quickbooks_customer", *[f"sales_{y}" for y in years], "last_year_with_sales"])
            for name in unlinked:
                by_year = totals[name]
                last = max((y for y, v in by_year.items() if v > 0), default="")
                writer.writerow([name, *[round(by_year.get(y, 0.0), 2) for y in years], last])

        print(
            f"Read {len(files)} QuickBooks exports ({years[0]}-{years[-1]}): {len(records)} customer-months, "
            f"{len(customer_names)} customers.\n"
            f"Added {added}, updated {updated} monthly sales rows.\n"
            f"Linked to a Mobisoft account: {len(customer_names) - len(unlinked)} customers; "
            f"{len(unlinked)} with no 2026 visits listed in {UNLINKED_CSV_OUT}."
        )
    finally:
        db.close()


if __name__ == "__main__":
    import_quickbooks()
