"""Rebuild the local real-data database from the raw files, in one step.

There are no migrations on purpose (see README): every table here is
recreated from files under data/raw/ -- Mobisoft visits, QuickBooks sales,
the state license file -- so when a model changes, the fix is to drop the
tables and run the imports again instead of hand-writing ALTER TABLEs.

What lives only in the database is what a manager typed in -- overrides
(visit interval, weekday, pinned grade) and the reps (names, roles, who has
left, each one's Mobisoft agent code -- AGENTS D19 -- and their standard
week, days off and this week's hours) -- and each
account's grade history, which the grade rules compare against (a drop is
watched before it's made). All are saved first and put back afterward;
the reps go back before the re-import, so it finds every agent code
already taken instead of creating placeholder reps, and the grade history
goes back before grades are recorded for the re-imported data. Route plans are
not kept -- they're a snapshot of the routes on the day they were made, and
get regenerated from the Routes tab.

Refuses to run against anything but a local database.

Run: python -m app.db.rebuild_local        (asks before wiping)
     python -m app.db.rebuild_local --yes  (no prompt)
"""

import argparse
import sys
from collections import Counter
from datetime import datetime, timezone

from sqlalchemy import select

from app.core.access import is_local_database
from app.core.config import settings
from app.db import migrations
from app.db.base import Base, SessionLocal, engine
from app.db.import_mobisoft import IMPORT_SOURCE, MOBISOFT_CSV, import_data
from app.db.import_prospects import LICENSE_CSV, ZCTA_TXT, import_prospects
from app.db.import_quickbooks import import_quickbooks
from app.db.models import (
    Account,
    AccountGradeHistory,
    ImportBatch,
    LocationSource,
    Rep,
    RepDayOff,
    RepWorkDay,
)
from app.services.grade_history import record_grades

_OVERRIDE_FIELDS = ("override_interval_days", "override_weekday", "override_grade")
# A location a manager typed or dropped on the map (S-1.8) is kept too --
# the rebuilt import would otherwise put back the QuickBooks address, or none.
_LOCATION_FIELDS = ("street_address", "city", "zip_code", "latitude", "longitude", "location_source")


def _account_ref(account: Account) -> dict:
    return {"code": account.mobisoft_code, "name": account.name}


class _AccountFinder:
    """Finds a rebuilt account from a saved reference: by its Mobisoft
    customer code when it had one, since names change in Mobisoft and
    repeat across chain stores; otherwise by name, but only when exactly
    one account has it -- a guess would put a manager's pin or a grade
    history on the wrong store."""

    def __init__(self, db):
        accounts = db.execute(select(Account.id, Account.name, Account.mobisoft_code)).all()
        self.by_code = {code: account_id for account_id, _, code in accounts if code}
        counts = Counter(name for _, name, _ in accounts)
        self.by_name = {name: account_id for account_id, name, _ in accounts if counts[name] == 1}

    def find(self, ref: dict) -> int | None:
        return self.by_code.get(ref["code"]) if ref["code"] else self.by_name.get(ref["name"])


def save_overrides() -> list[dict]:
    db = SessionLocal()
    try:
        return [
            {
                **_account_ref(a),
                **{f: getattr(a, f) for f in _OVERRIDE_FIELDS},
                **({f: getattr(a, f) for f in _LOCATION_FIELDS} if a.location_source == LocationSource.MANAGER else {}),
            }
            for a in db.execute(select(Account)).scalars()
            if any(getattr(a, f) is not None for f in _OVERRIDE_FIELDS) or a.location_source == LocationSource.MANAGER
        ]
    finally:
        db.close()


def restore_overrides(saved: list[dict]) -> list[str]:
    """Returns the names of accounts that couldn't be found after the rebuild."""
    db = SessionLocal()
    try:
        finder = _AccountFinder(db)
        missing = []
        for entry in saved:
            account_id = finder.find(entry)
            if account_id is None:
                missing.append(entry["name"])
                continue
            account = db.get(Account, account_id)
            for f in _OVERRIDE_FIELDS:
                setattr(account, f, entry[f])
            for f in _LOCATION_FIELDS:
                if f in entry:
                    setattr(account, f, entry[f])
        db.commit()
        return sorted(missing)
    finally:
        db.close()


def save_reps() -> list[dict]:
    db = SessionLocal()
    try:
        return [
            {
                "name": rep.name,
                "role": rep.role,
                "hire_date": rep.hire_date,
                "is_active": rep.is_active,
                "needs_review": rep.needs_review,
                "agent_code": rep.agent_code,
                # The week a manager set (S-3.5, S-3.10).
                "standard_weekdays": rep.standard_weekdays,
                "standard_start": rep.standard_start,
                "standard_end": rep.standard_end,
                "max_stops_per_day": rep.max_stops_per_day,
                "days_off": [d.day for d in rep.days_off],
                "work_days": [(w.day, w.start, w.end) for w in rep.work_days],
            }
            for rep in db.execute(select(Rep).order_by(Rep.id)).scalars()
        ]
    finally:
        db.close()


def restore_reps(saved: list[dict]) -> None:
    db = SessionLocal()
    try:
        for fields in saved:
            fields = dict(fields)
            days_off = [RepDayOff(day=d) for d in fields.pop("days_off", [])]
            work_days = [RepWorkDay(day=d, start=s, end=e) for d, s, e in fields.pop("work_days", [])]
            db.add(Rep(**fields, days_off=days_off, work_days=work_days))
        db.commit()
    finally:
        db.close()


_HISTORY_FIELDS = ("recorded_on", "recorded_at", "grade", "previous_grade", "flag", "monthly_sales", "reason", "cause")


def save_grade_history() -> list[dict]:
    """Oldest first, each with its account's code and name. The imports
    they came from are rebuilt with new ids, so the link to them isn't kept."""
    db = SessionLocal()
    try:
        rows = db.execute(select(AccountGradeHistory).order_by(AccountGradeHistory.id)).scalars()
        return [{**_account_ref(row.account), **{f: getattr(row, f) for f in _HISTORY_FIELDS}} for row in rows]
    finally:
        db.close()


def restore_grade_history(saved: list[dict]) -> list[str]:
    """Returns the names of accounts that couldn't be found after the rebuild."""
    db = SessionLocal()
    try:
        finder = _AccountFinder(db)
        missing = set()
        for entry in saved:
            account_id = finder.find(entry)
            if account_id is None:
                missing.add(entry["name"])
                continue
            db.add(AccountGradeHistory(account_id=account_id, **{f: entry[f] for f in _HISTORY_FIELDS}))
        db.commit()
        return sorted(missing)
    finally:
        db.close()


def record_rebuilt_grades() -> int:
    """Grade the rebuilt data against the restored history, recorded under
    the rebuild's Mobisoft import. Returns how many rows were written."""
    db = SessionLocal()
    try:
        batch = db.execute(
            select(ImportBatch).where(ImportBatch.source == IMPORT_SOURCE).order_by(ImportBatch.id.desc())
        ).scalars().first()
        count = len(record_grades(db, datetime.now(tz=timezone.utc).date(), batch))
        db.commit()
        return count
    finally:
        db.close()


def rebuild(confirm: bool = True) -> None:
    if not is_local_database(settings.database_url):
        sys.exit("Refusing to rebuild: DATABASE_URL doesn't point at a local database.")
    if not MOBISOFT_CSV.exists():
        sys.exit(
            f"Missing {MOBISOFT_CSV} -- nothing was changed. Put the raw exports in place first."
        )
    if confirm:
        answer = input(
            "This drops every table in the local database and re-imports from data/raw/. Continue? [y/N] "
        )
        if answer.strip().lower() != "y":
            sys.exit("Cancelled -- nothing was changed.")

    # Read before dropping; a fresh database simply has no tables yet.
    try:
        overrides = save_overrides()
    except Exception:  # noqa: BLE001 -- tables missing or out of date; nothing to keep
        overrides = []
    print(f"Saved {len(overrides)} visit-interval override(s).")
    try:
        reps = save_reps()
    except Exception:  # noqa: BLE001 -- tables missing or out of date; nothing to keep
        reps = []
    print(f"Saved {len(reps)} rep(s).")
    try:
        grade_history = save_grade_history()
    except Exception:  # noqa: BLE001 -- tables missing or out of date; nothing to keep
        grade_history = []
    print(f"Saved {len(grade_history)} grade history row(s).")

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    # Built from the models, so it is already at the latest migration.
    with engine.begin() as connection:
        migrations.stamp(connection)
    restore_reps(reps)

    print("\n== Mobisoft visits")
    import_data(grades=False)
    print("\n== QuickBooks sales")
    import_quickbooks()
    print("\n== Prospects")
    if LICENSE_CSV.exists() and ZCTA_TXT.exists():
        import_prospects()
    else:
        print(f"Skipped: license files not found in {LICENSE_CSV.parent}.")

    missing = restore_overrides(overrides)
    print(f"\nRestored {len(overrides) - len(missing)} override(s).")
    if missing:
        print(
            "These accounts no longer exist, so their overrides were dropped: " + ", ".join(missing)
        )
    missing = restore_grade_history(grade_history)
    print(f"Restored the grade history ({len(grade_history)} row(s)).")
    if missing:
        print("These accounts no longer exist, so their grade history was dropped: " + ", ".join(missing))
    print(f"Recorded {record_rebuilt_grades()} grade change(s) for the rebuilt data.")
    print("Done. Restart the backend server to pick up any code changes.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    rebuild(confirm=not parser.parse_args().yes)
