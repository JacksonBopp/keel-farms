"""The Accounts tab: manually adding accounts, toggling them
Active/Inactive and choosing their rep, independent of the automatic import
pipelines (import_mobisoft.py, import_prospects.py). An inactive account is
hidden from routing and the Dashboard's recommendations, but keeps its visit
history and reappears exactly as it was if reactivated.

Who owns an account (S-3.3): the importer gives a new account the rep who
filed most of its surveys, and never changes it afterwards. A manager
changes it here. An active account whose rep has left is listed with a
suggested new owner (accounts_needing_rep) until a manager assigns one --
planning lists it as "Rep inactive" meanwhile.
"""

from collections import Counter
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Account, Rep
from app.services.arrival import restrictions_of
from app.services.distance import haversine_miles
from app.services.grading import grade_all_accounts


class AccountNotFoundError(Exception):
    pass


class RepNotFoundError(Exception):
    pass


class InactiveRepError(Exception):
    """An account can only be given to a rep who is still working."""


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
        # The map pin (null when the account has none, S-1.8) and who set it.
        "latitude": account.latitude,
        "longitude": account.longitude,
        "location_source": account.location_source.value if account.location_source else None,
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
    _active_rep_or_raise(db, rep_id)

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


def _active_rep_or_raise(db: Session, rep_id: int) -> Rep:
    rep = db.get(Rep, rep_id)
    if rep is None:
        raise RepNotFoundError(f"No rep with id {rep_id}")
    if not rep.is_active:
        raise InactiveRepError(f"{rep.name} is marked as left -- choose an active rep")
    return rep


def set_account_rep(db: Session, account_id: int, rep_id: int) -> dict:
    """Give an account to another (active) rep. Plans already made keep
    their stops; a reset plan routes it under the new rep."""
    return reassign_accounts(db, [(account_id, rep_id)])[0]


def reassign_accounts(db: Session, assignments: list[tuple[int, int]]) -> list[dict]:
    """Give each account (account id, rep id) to its rep, all or none:
    every account and rep is checked before anything changes."""
    changes = []
    for account_id, rep_id in assignments:
        account = db.get(Account, account_id)
        if account is None:
            raise AccountNotFoundError(f"No account with id {account_id}")
        changes.append((account, _active_rep_or_raise(db, rep_id)))
    for account, rep in changes:
        account.rep = rep
    db.commit()

    grade_by_id = grade_all_accounts(db, datetime.now(tz=timezone.utc).date())
    for account, _ in changes:
        db.refresh(account)
    return [_serialize(account, grade_by_id) for account, _ in changes]


def _suggest_owner(account: Account, owned: list[Account]) -> tuple[Rep, str] | None:
    """A new owner for an account whose rep has left, and why: the active rep
    who visited it most, else the one with the most accounts in its city,
    else the one whose account is nearest. `owned` = active accounts of
    active reps. None when nothing points to anyone."""
    visits = Counter(v.rep for v in account.visits if v.rep.is_active)
    if visits:
        rep, count = max(visits.items(), key=lambda item: (item[1], -item[0].id))
        return rep, f"Visited it {count} {'time' if count == 1 else 'times'}."
    in_city = Counter(a.rep for a in owned if a.city and a.city != "Unknown" and a.city == account.city)
    if in_city:
        rep, count = max(in_city.items(), key=lambda item: (item[1], -item[0].id))
        return rep, f"Has {count} {'account' if count == 1 else 'accounts'} in {account.city}."
    if account.latitude is not None and account.longitude is not None:
        placed = [a for a in owned if a.latitude is not None and a.longitude is not None]
        if placed:
            nearest = min(
                placed,
                key=lambda a: (haversine_miles(account.latitude, account.longitude, a.latitude, a.longitude), a.id),
            )
            miles = haversine_miles(account.latitude, account.longitude, nearest.latitude, nearest.longitude)
            return nearest.rep, f"Has the closest account, {miles:.0f} mi away."
    return None


def accounts_needing_rep(db: Session) -> list[dict]:
    """Active accounts whose rep has left, each with a suggested new owner
    (or none) -- what Manage Accounts asks the manager to assign."""
    accounts = (
        db.execute(
            select(Account)
            .where(Account.is_active)
            .options(selectinload(Account.rep), selectinload(Account.visits))
            .order_by(Account.name)
        )
        .scalars()
        .all()
    )
    owned = [a for a in accounts if a.rep.is_active]
    result = []
    for account in accounts:
        if account.rep.is_active:
            continue
        suggestion = _suggest_owner(account, owned)
        result.append(
            {
                "account_id": account.id,
                "account_name": account.name,
                "city": account.city,
                "rep_id": account.rep_id,
                "rep_name": account.rep.name,
                "suggested_rep_id": suggestion[0].id if suggestion else None,
                "suggested_rep_name": suggestion[0].name if suggestion else None,
                "suggestion_reason": suggestion[1] if suggestion else None,
            }
        )
    return result

