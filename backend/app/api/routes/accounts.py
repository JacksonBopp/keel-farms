from datetime import datetime, time, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.db.models import Account, AccountType
from app.services.account_location import (
    LocationOutOfBoundsError,
    accounts_needing_location,
    locate_address,
    set_location,
)
from app.services.account_management import (
    AccountNotFoundError,
    InactiveRepError,
    RepNotFoundError,
    accounts_needing_rep,
    create_account,
    list_accounts,
    reassign_accounts,
    set_account_active,
    set_account_rep,
)
from app.services.arrival import restrictions_of
from app.services.grade_history import account_grade_history, record_manager_grade
from app.services.grading import GRADE_ORDER
from app.services.overdue import overdue_accounts

router = APIRouter()


class AccountOverrideUpdate(BaseModel):
    override_interval_days: int | None = None
    override_weekday: int | None = None
    override_grade: str | None = None


@router.get("/accounts")
def get_accounts(db: Session = Depends(get_db)) -> list[dict]:
    """The Accounts tab: every account, active and inactive, with its
    current grade/rank for context.
    """
    return list_accounts(db)


@router.get("/accounts/{account_id}/grade-history")
def get_account_grade_history(account_id: int, db: Session = Depends(get_db)) -> list[dict]:
    """The account's recorded grades, newest first: each change, why, and
    whether an import or a manager made it."""
    history = account_grade_history(db, account_id)
    if history is None:
        raise HTTPException(status_code=404, detail="Account not found")
    return history


class AccountCreate(BaseModel):
    name: str
    account_type: AccountType
    city: str
    rep_id: int
    street_address: str | None = None
    zip_code: str | None = None
    latitude: float | None = None
    longitude: float | None = None


@router.post("/accounts")
def post_account(body: AccountCreate, db: Session = Depends(get_db)) -> dict:
    try:
        return create_account(
            db,
            name=body.name,
            account_type=body.account_type,
            city=body.city,
            rep_id=body.rep_id,
            street_address=body.street_address,
            zip_code=body.zip_code,
            latitude=body.latitude,
            longitude=body.longitude,
        )
    except (RepNotFoundError, InactiveRepError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class AccountStatusUpdate(BaseModel):
    is_active: bool


@router.patch("/accounts/{account_id}/status")
def patch_account_status(account_id: int, body: AccountStatusUpdate, db: Session = Depends(get_db)) -> dict:
    """Deactivating an account hides it from routing and the Dashboard's
    recommendations, but keeps its visit history -- reactivating brings it
    right back.
    """
    try:
        return set_account_active(db, account_id, body.is_active)
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class AccountRepUpdate(BaseModel):
    rep_id: int


@router.patch("/accounts/{account_id}/rep")
def patch_account_rep(account_id: int, body: AccountRepUpdate, db: Session = Depends(get_db)) -> dict:
    """A manager gives the account to another active rep (S-3.3)."""
    try:
        return set_account_rep(db, account_id, body.rep_id)
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (RepNotFoundError, InactiveRepError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/accounts/needs-rep")
def get_accounts_needing_rep(db: Session = Depends(get_db)) -> list[dict]:
    """Active accounts whose rep has left, each with a suggested new owner."""
    return accounts_needing_rep(db)


class RepAssignment(BaseModel):
    account_id: int
    rep_id: int


class RepAssignments(BaseModel):
    assignments: list[RepAssignment] = Field(min_length=1)


@router.post("/accounts/reassign")
def post_reassign_accounts(body: RepAssignments, db: Session = Depends(get_db)) -> list[dict]:
    """Several accounts to new reps at once -- all saved, or none if any
    account or rep is wrong."""
    try:
        return reassign_accounts(db, [(a.account_id, a.rep_id) for a in body.assignments])
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (RepNotFoundError, InactiveRepError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/accounts/overdue")
def get_overdue_accounts(db: Session = Depends(get_db)) -> dict:
    """Every active account past its visit cadence, most overdue first, and
    the ones never visited (S-2.4) -- with when visits were last imported."""
    return overdue_accounts(db)


@router.get("/accounts/needs-location")
def get_accounts_needing_location(db: Session = Depends(get_db)) -> list[dict]:
    """Active accounts with no map pin, and why (S-1.8)."""
    return accounts_needing_location(db)


class AddressLookup(BaseModel):
    street_address: str = Field(min_length=1)
    city: str = Field(min_length=1)
    zip_code: str | None = None


@router.post("/accounts/{account_id}/locate")
def post_locate_account(account_id: int, body: AddressLookup, db: Session = Depends(get_db)) -> dict:
    """Where a typed address is, for the manager to confirm -- nothing is
    saved. `found` is false when no geocoder places it (or none answers):
    the manager drops the pin by hand instead."""
    account = db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail=f"No account with id {account_id}")
    found = locate_address(body.street_address, body.city, body.zip_code, business_name=account.name)
    return {"found": True, **found} if found else {"found": False}


class LocationUpdate(BaseModel):
    street_address: str | None = None
    city: str = Field(min_length=1)
    zip_code: str | None = None
    latitude: float
    longitude: float


@router.patch("/accounts/{account_id}/location")
def patch_account_location(account_id: int, body: LocationUpdate, db: Session = Depends(get_db)) -> dict:
    """Save the address and pin a manager confirmed (S-1.8)."""
    try:
        return set_location(
            db, account_id, body.street_address, body.city, body.zip_code, body.latitude, body.longitude
        )
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LocationOutOfBoundsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.patch("/accounts/{account_id}/override")
def update_account_override(
    account_id: int,
    body: AccountOverrideUpdate,
    db: Session = Depends(get_db),
) -> dict:
    """Specification 3.2.2 -- a manager pins a specific visit interval
    and/or weekday for an account, overriding the computed recommendation.
    override_weekday is stored and returned but not enforced by
    generate_routes() -- see resolve_visit_interval_days's docstring.

    override_grade pins the grade letter itself (Accounts tab), rather
    than just the cadence -- see grade_account's docstring. Pinning or
    unpinning a grade is recorded in the account's grade history.
    """
    if body.override_weekday is not None and not (0 <= body.override_weekday <= 6):
        raise HTTPException(status_code=422, detail="override_weekday must be 0 (Monday) through 6 (Sunday)")
    if body.override_interval_days is not None and body.override_interval_days <= 0:
        raise HTTPException(status_code=422, detail="override_interval_days must be positive")
    if body.override_grade is not None and body.override_grade not in GRADE_ORDER:
        raise HTTPException(status_code=422, detail=f"override_grade must be one of {GRADE_ORDER}")

    account = db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")

    pin_changed = account.override_grade != body.override_grade
    account.override_interval_days = body.override_interval_days
    account.override_weekday = body.override_weekday
    account.override_grade = body.override_grade
    if pin_changed:
        record_manager_grade(db, account, datetime.now(tz=timezone.utc).date())
    db.commit()

    return {
        "account_id": account.id,
        "override_interval_days": account.override_interval_days,
        "override_weekday": account.override_weekday,
        "override_weekday_enforced": False,
        "override_grade": account.override_grade,
    }


class ReceivingUpdate(BaseModel):
    """S-3.11. Replaces all three: an empty list and nulls clear them."""

    blocked_weekdays: list[int] = Field(default_factory=list)
    receiving_start: time | None = None
    receiving_end: time | None = None


@router.patch("/accounts/{account_id}/receiving")
def update_account_receiving(account_id: int, body: ReceivingUpdate, db: Session = Depends(get_db)) -> dict:
    """When the store takes visits: the weekdays it can't (0 = Monday) and
    the hours it receives. New route plans keep every stop inside them;
    a saved plan flags a stop that no longer is."""
    if any(not 0 <= d <= 6 for d in body.blocked_weekdays):
        raise HTTPException(status_code=422, detail="blocked_weekdays must be 0 (Monday) through 6 (Sunday)")
    if body.receiving_start and body.receiving_end and body.receiving_start >= body.receiving_end:
        raise HTTPException(status_code=422, detail="Receiving hours must end after they start")
    account = db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")

    account.blocked_weekdays = sorted(set(body.blocked_weekdays)) or None
    account.receiving_start = body.receiving_start
    account.receiving_end = body.receiving_end
    db.commit()
    return {"account_id": account.id, **restrictions_of(account)}
