"""One-time clean-up: remove visit intervals the route-sheet import pinned.

Until 2026-10, importing the sponsor's route sheet wrote each account's
"Suggested Service Frequency" into Account.override_interval_days -- the
manager's pinned interval, which wins over the grade. The import no longer
does that (AGENTS D24), but databases built before keep those pins, and
rebuild_local carries pins through a rebuild. This clears them, so those
accounts follow their grade.

A pin counts as written by the sheet when the account has a route-sheet
snapshot and the pin equals the days the old import derived from that
snapshot's frequency. (A manager pin that happens to equal it would be
cleared too -- before real use of the app, there are none to lose.)

Run: python -m app.db.clear_sheet_intervals          (lists what it would clear)
     python -m app.db.clear_sheet_intervals --apply  (clears them)
"""

import argparse
import re

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.base import SessionLocal
from app.db.models import Account

# How the old route-sheet import turned a frequency into days.
_OLD_FREQUENCY_DAYS = {
    "weekly": 7,
    "biweekly": 14,
    "monthly": 30,
    "every 3-4 weeks": 28,
    "3 weeks": 21,
}


def old_sheet_interval(frequency: str | None) -> int | None:
    """The interval the old route-sheet import pinned for this frequency."""
    normalized = re.sub(r"\s+", " ", (frequency or "").strip().lower().replace("-", " "))
    if normalized == "bi weekly":
        normalized = "biweekly"
    if normalized == "every 3 4 weeks":
        normalized = "every 3-4 weeks"
    return _OLD_FREQUENCY_DAYS.get(normalized)


def sheet_pinned_accounts(db: Session) -> list[Account]:
    accounts = db.execute(
        select(Account).where(Account.override_interval_days.is_not(None)).options(selectinload(Account.route_snapshot))
    ).scalars()
    return [
        a
        for a in accounts
        if a.route_snapshot is not None
        and a.override_interval_days == old_sheet_interval(a.route_snapshot.source_service_frequency)
    ]


def clear_sheet_intervals(db: Session, apply: bool) -> int:
    """Returns how many pins were (or, without apply, would be) cleared."""
    accounts = sheet_pinned_accounts(db)
    if apply:
        for account in accounts:
            account.override_interval_days = None
        db.commit()
    return len(accounts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--apply", action="store_true", help="clear the pins (default: only count them)")
    apply = parser.parse_args().apply
    session = SessionLocal()
    try:
        count = clear_sheet_intervals(session, apply)
    finally:
        session.close()
    if apply:
        print(f"Cleared {count} visit interval(s) the route-sheet import had pinned.")
    else:
        print(f"{count} visit interval(s) were pinned by the route-sheet import. Rerun with --apply to clear them.")
