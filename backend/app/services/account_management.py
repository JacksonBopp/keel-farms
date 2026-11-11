"""The Accounts tab: manually adding accounts and toggling them
Active/Inactive, independent of the automatic import pipelines
(import_mobisoft.py, import_prospects.py). An inactive account is hidden
from routing and the Dashboard's recommendations, but keeps its visit
history and reappears exactly as it was if reactivated.
"""

from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Account, Rep
from app.services.arrival import restrictions_of
from app.services.grading import grade_all_accounts


class AccountNotFoundError(Exception):
    pass


class RepNotFoundError(Exception):
    pass


def _serialize(account: Account, grade_by_id: dict) -> dict:
    grade = grade_by_id.get(account.id)
    # The sponsor's route-sheet grade is history, shown with the date it was
    # imported -- the account's grade comes from its visits (AGENTS D24).
    snapshot = account.route_snapshot
    return {
        "id": account.id,
        "name": account.name,
        "account_type": account.account_type.value,
        "city": account.city,
        "street_address": account.street_address,
        "zip_code": account.zip_code,
        "rep_id": account.rep_id,
        "rep_name": account.rep.name,
        "is_active": account.is_active,
        "created_at": account.created_at.isoformat(),
        "updated_at": account.updated_at.isoformat(),
        "override_interval_days": account.override_interval_days,
        "override_weekday": account.override_weekday,
        "override_grade": account.override_grade,
        "grade": grade.grade if grade else None,
        "grade_action": grade.action if grade else None,
        "grade_reason": grade.reason if grade else None,
        # watching / dropped / falling_fast (grading.py), or null.
        "grade_flag": grade.flag if grade else None,
        "sheet_grade": snapshot.source_grade if snapshot else None,
        "sheet_grade_date": snapshot.imported_at.date().isoformat() if snapshot else None,
        # Delivery restrictions (S-3.11): weekdays 0 = Monday, times "HH:MM".
        **restrictions_of(account),
    }


def list_accounts(db: Session, as_of: date | None = None) -> list[dict]:
    as_of = as_of or datetime.now(tz=timezone.utc).date()
    accounts = (
        db.execute(
            select(Account).options(selectinload(Account.visits), selectinload(Account.route_snapshot)).order_by(Account.name)
        ).scalars().all()
    )
    grade_by_id = grade_all_accounts(db, as_of)
    return [_serialize(a, grade_by_id) for a in accounts]


def create_account(
    db: Session,
    name: str,
    account_type,
    city: str,
    rep_id: int,
    street_address: str | None = None,
    zip_code: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
) -> dict:
    if db.get(Rep, rep_id) is None:
        raise RepNotFoundError(f"No rep with id {rep_id}")

    account = Account(
        name=name,
        account_type=account_type,
        city=city,
        street_address=street_address,
        zip_code=zip_code,
        latitude=latitude,
        longitude=longitude,
        rep_id=rep_id,
        is_active=True,
    )
    db.add(account)
    db.commit()
    db.refresh(account)

    grade_by_id = grade_all_accounts(db, datetime.now(tz=timezone.utc).date())
    return _serialize(account, grade_by_id)


def set_account_active(db: Session, account_id: int, is_active: bool) -> dict:
    account = db.get(Account, account_id)
    if account is None:
        raise AccountNotFoundError(f"No account with id {account_id}")

    account.is_active = is_active
    db.commit()
    db.refresh(account)

    grade_by_id = grade_all_accounts(db, datetime.now(tz=timezone.utc).date())
    return _serialize(account, grade_by_id)
