"""Accounts past their visit cadence (SRS S-2.4): every active account whose
days since its last visit exceed its interval, with how many days overdue.

Due dates are route planning's own (routing.due_stops_by_account), from
real visits only, so the dashboard and the Routes page always agree. The
interval is the grade's cadence (A 7, B 14, C 30 days), a new account's
(S-2.7) or a manager's pinned one; On-Demand (D) accounts have none and are
never overdue. Accounts never visited aren't overdue -- they are listed
apart, as "not visited yet" (S-2.2).

Overdue is measured against today, the same calendar route planning uses.
A Mobisoft export is a snapshot, though: visits made since the last import
aren't known yet, so the result says when visits were last imported and
whether that is old enough to make the list look worse than it is.
"""

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Visit
from app.services.routing import due_stops_by_account

# Visits older than this at the last import: say so, since accounts visited
# since then still show as overdue.
STALE_IMPORT_DAYS = 7


def overdue_accounts(db: Session, as_of: date | None = None) -> dict:
    as_of = as_of or datetime.now(tz=timezone.utc).date()
    latest = db.execute(select(func.max(Visit.visit_date))).scalar()
    overdue, not_visited = [], []
    for due in due_stops_by_account(db, as_of).values():
        entry = {
            "account_id": due["account_id"],
            "account_name": due["account_name"],
            "city": due["city"],
            "rep_name": due["rep_name"],
            "grade": due["grade"],
            "interval_days": due["effective_interval_days"],
        }
        days_since = due["days_since_last_visit"]
        if days_since is None:
            not_visited.append(entry)
            continue
        days_overdue = (as_of - due["due_date"]).days
        if days_overdue > 0:
            overdue.append(
                {
                    **entry,
                    "last_visit_date": (as_of - timedelta(days=days_since)).isoformat(),
                    "due_date": due["due_date"].isoformat(),
                    "days_overdue": days_overdue,
                }
            )
    overdue.sort(key=lambda e: (-e["days_overdue"], e["account_name"]))
    not_visited.sort(key=lambda e: e["account_name"])
    import_age = (as_of - latest).days if latest else None
    return {
        "as_of": as_of.isoformat(),
        "visits_imported_through": latest.isoformat() if latest else None,
        "import_age_days": import_age,
        "stale_import": import_age is not None and import_age > STALE_IMPORT_DAYS,
        "overdue": overdue,
        "not_visited": not_visited,
    }
