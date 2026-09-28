from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.db.models import Account

router = APIRouter()


class AccountOverrideUpdate(BaseModel):
    override_interval_days: int | None = None
    override_weekday: int | None = None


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
    """
    if body.override_weekday is not None and not (0 <= body.override_weekday <= 6):
        raise HTTPException(status_code=422, detail="override_weekday must be 0 (Monday) through 6 (Sunday)")
    if body.override_interval_days is not None and body.override_interval_days <= 0:
        raise HTTPException(status_code=422, detail="override_interval_days must be positive")

    account = db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")

    account.override_interval_days = body.override_interval_days
    account.override_weekday = body.override_weekday
    db.commit()

    return {
        "account_id": account.id,
        "override_interval_days": account.override_interval_days,
        "override_weekday": account.override_weekday,
        "override_weekday_enforced": False,
    }
