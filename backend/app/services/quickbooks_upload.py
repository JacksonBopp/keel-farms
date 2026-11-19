"""Uploading a QuickBooks "Sales by Customer Summary" export from the app.

The monthly companion to the Mobisoft upload (mobisoft_upload.py), so no
import needs the command line. The manager first sees what the file would
change -- months added and updated, how many customers link to an account,
the biggest customers with no account -- then applies it. Both run the
same save as the command-line import (import_quickbooks.save_sales); a
preview rolls its transaction back, and an apply commits everything at
once, so a failed apply changes nothing.

Last year's sales feed the grades (a fallen-off account is Drop rather
than Call Only), so an apply records grade changes the same way a
Mobisoft import does. One import of any kind runs at a time.
"""

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.db.import_quickbooks import SalesImport, parse_sales_summary, save_sales
from app.services.grade_history import record_grades, summarize_changes
from app.services.mobisoft_upload import _locked

# How many of the customers with no account the summary lists by name.
UNLINKED_SHOWN = 20


def _summary(filename: str, result: SalesImport) -> dict:
    return {
        "filename": filename,
        "years": result.years,
        "customers": result.customers,
        "customer_months": result.customer_months,
        "months_added": result.added,
        "months_updated": result.updated,
        "months_unchanged": result.unchanged,
        "linked_customers": result.customers - len(result.unlinked),
        "unlinked_customers": len(result.unlinked),
        "unlinked": [
            {"customer": name, "total": round(sum(by_year.values()), 2)}
            for name, by_year in result.unlinked[:UNLINKED_SHOWN]
        ],
    }


def preview_quickbooks_upload(db: Session, filename: str, content: bytes) -> dict:
    """What importing this export would change. Nothing is saved.
    Raises QuickBooksFileError if it isn't a Sales by Customer Summary."""
    records = parse_sales_summary(content, filename)

    def run() -> dict:
        try:
            return _summary(filename, save_sales(db, records))
        finally:
            db.rollback()

    return _locked(run)


def apply_quickbooks_upload(db: Session, filename: str, content: bytes) -> dict:
    """Import the export, all or nothing, and record the grade changes it
    causes. Applying the same file again changes nothing."""
    records = parse_sales_summary(content, filename)

    def run() -> dict:
        try:
            result = save_sales(db, records)
            grade_records = record_grades(db, datetime.now(tz=timezone.utc).date(), None)
            db.commit()
        except Exception:
            db.rollback()
            raise
        return {**_summary(filename, result), **summarize_changes(grade_records)}

    return _locked(run)
