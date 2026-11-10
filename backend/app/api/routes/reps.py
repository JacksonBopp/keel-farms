from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.db.models import RepRole
from app.services.rep_performance import LOOKBACK_DAYS, rep_performance
from app.services.reps import (
    InvalidRepError,
    RepConflictError,
    RepNotFoundError,
    create_rep,
    list_reps,
    set_day_off,
    update_rep,
)

router = APIRouter()


@router.get("/reps")
def get_reps(db: Session = Depends(get_db)) -> list[dict]:
    return list_reps(db)


class RepCreate(BaseModel):
    name: str
    role: RepRole | None = None
    hire_date: date | None = None
    agent_code: str | None = None


@router.post("/reps")
def post_rep(body: RepCreate, db: Session = Depends(get_db)) -> dict:
    try:
        return create_rep(db, body.name, body.role, body.hire_date, body.agent_code)
    except InvalidRepError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RepConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


class RepUpdate(BaseModel):
    """Only the fields sent are changed; send null to clear role or
    hire_date."""

    name: str | None = None
    role: RepRole | None = None
    hire_date: date | None = None
    is_active: bool | None = None
    agent_code: str | None = None


@router.patch("/reps/{rep_id}")
def patch_rep(rep_id: int, body: RepUpdate, db: Session = Depends(get_db)) -> dict:
    """A manager names a rep the importer created ("Agent 0005"), or edits
    any rep. See update_rep for the rules."""
    try:
        return update_rep(db, rep_id, body.model_dump(exclude_unset=True))
    except RepNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvalidRepError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RepConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.put("/reps/{rep_id}/days-off/{day}")
def put_day_off(rep_id: int, day: date, db: Session = Depends(get_db)) -> dict:
    """Mark the rep unavailable on `day` (S-3.10): new plans give them no stops."""
    try:
        return set_day_off(db, rep_id, day, off=True)
    except RepNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/reps/{rep_id}/days-off/{day}")
def delete_day_off(rep_id: int, day: date, db: Session = Depends(get_db)) -> dict:
    try:
        return set_day_off(db, rep_id, day, off=False)
    except RepNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/reps/performance")
def get_rep_performance(
    lookback_days: int = Query(LOOKBACK_DAYS, ge=1, le=365),
    db: Session = Depends(get_db),
) -> list[dict]:
    return rep_performance(db, lookback_days=lookback_days)
