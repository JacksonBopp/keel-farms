"""Rebuild the local real-data database from the raw files, in one step.

There are no migrations on purpose (see README): every table here is
recreated from files under data/raw/ -- Mobisoft visits, QuickBooks sales,
the state license file -- so when a model changes, the fix is to drop the
tables and run the imports again instead of hand-writing ALTER TABLEs.

What lives only in the database is what a manager typed in -- overrides
(visit interval, weekday, pinned grade) and the reps (names, roles, who has
left, and each one's Mobisoft agent code -- AGENTS D19) -- and each
account's grade history, which the grade rules compare against (a drop is
watched before it's made). All are saved first and put back afterward;
the reps go back before the re-import, so it finds every agent code
already taken instead of creating placeholder reps, and the grade history
goes back before grades are recorded for the re-imported data. Route plans are
not kept -- they're a snapshot of the routes on the day they were made, and
get regenerated from the Plan tab.

Refuses to run against anything but a local database.

Run: python -m app.db.rebuild_local        (asks before wiping)
     python -m app.db.rebuild_local --yes  (no prompt)
"""

import argparse
import sys
from datetime import datetime, timezone
from urllib.parse import urlparse

from sqlalchemy import select

from app.core.config import settings
from app.db.base import Base, SessionLocal, engine
from app.db.import_mobisoft import IMPORT_SOURCE, MOBISOFT_CSV, import_data
from app.db.import_prospects import LICENSE_CSV, ZCTA_TXT, import_prospects
from app.db.import_quickbooks import import_quickbooks
from app.db.models import Account, AccountGradeHistory, ImportBatch, Rep
from app.services.grade_history import record_grades

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "db"}  # "db" = the docker-compose service


def is_local_database(url: str) -> bool:
    host = urlparse(url.replace("+psycopg", "")).hostname
    return url.startswith("sqlite") or host in LOCAL_HOSTS


Overrides = tuple[int | None, int | None, str | None]  # interval, weekday, grade


def save_overrides() -> dict[str, Overrides]:
    db = SessionLocal()
    try:
        return {
            a.name: (a.override_interval_days, a.override_weekday, a.override_grade)
            for a in db.execute(select(Account)).scalars()
            if a.override_interval_days is not None or a.override_weekday is not None or a.override_grade is not None
        }
    finally:
        db.close()


def restore_overrides(saved: dict[str, Overrides]) -> list[str]:
    """Returns the account names that no longer exist after the rebuild."""
    db = SessionLocal()
    try:
        accounts = db.execute(select(Account).where(Account.name.in_(saved))).scalars().all()
        for account in accounts:
            account.override_interval_days, account.override_weekday, account.override_grade = saved[account.name]
        db.commit()
        return sorted(set(saved) - {a.name for a in accounts})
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
            }
            for rep in db.execute(select(Rep).order_by(Rep.id)).scalars()
        ]
    finally:
        db.close()


def restore_reps(saved: list[dict]) -> None:
    db = SessionLocal()
    try:
        db.add_all(Rep(**fields) for fields in saved)
        db.commit()
    finally:
        db.close()


_HISTORY_FIELDS = ("recorded_on", "recorded_at", "grade", "previous_grade", "flag", "monthly_sales", "reason", "cause")


def save_grade_history() -> list[dict]:
    """Oldest first, by account name. The imports they came from are
    rebuilt with new ids, so the link to them isn't kept."""
    db = SessionLocal()
    try:
        rows = db.execute(select(AccountGradeHistory).order_by(AccountGradeHistory.id)).scalars()
        return [{"account": row.account.name, **{f: getattr(row, f) for f in _HISTORY_FIELDS}} for row in rows]
    finally:
        db.close()


def restore_grade_history(saved: list[dict]) -> list[str]:
    """Returns the account names that no longer exist after the rebuild."""
    db = SessionLocal()
    try:
        ids = dict(db.execute(select(Account.name, Account.id)).all())
        db.add_all(
            AccountGradeHistory(account_id=ids[entry["account"]], **{f: entry[f] for f in _HISTORY_FIELDS})
            for entry in saved
            if entry["account"] in ids
        )
        db.commit()
        return sorted({entry["account"] for entry in saved} - set(ids))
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
        overrides = {}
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
