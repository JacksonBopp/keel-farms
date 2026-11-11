from datetime import date, time

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.db.models import RepRole
from app.services import manager_control
from app.services.manager_control import DAYS_IN_WEEK, week_start_for
from app.services.rep_performance import LOOKBACK_DAYS, rep_performance
from app.services.rep_week import InvalidWorkDayError, clear_work_day, set_work_day, week_setup
from app.services.reps import (
    InvalidRepError,
    RepConflictError,
    RepNotFoundError,
    create_rep,
    list_reps,
    set_day_off,
    set_standard_week,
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


class StandardWeek(BaseModel):
    """The rep's standard week (S-3.5). null in a field = not set: the
    check-in estimate (weekdays, stops) or the default hours apply."""

    weekdays: list[int] | None = None
    start: time | None = None
    end: time | None = None
    max_stops_per_day: int | None = None


@router.put("/reps/{rep_id}/standard-week")
def put_standard_week(rep_id: int, body: StandardWeek, db: Session = Depends(get_db)) -> dict:
    try:
        return set_standard_week(db, rep_id, body.weekdays, body.start, body.end, body.max_stops_per_day)
    except RepNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvalidRepError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# A route plan covers Monday to Saturday, so that is the week set up here.
SETUP_DAYS = DAYS_IN_WEEK - 1


@router.get("/reps/week")
def get_week_setup(day: date | None = None, db: Session = Depends(get_db)) -> dict:
    """Who works which day of the week containing `day` (default: this
    week), with their hours and stops a day -- the Routes page's setup grid."""
    # The same "today" as the plans use (UTC), so both show the same week.
    week_start = week_start_for(day or manager_control._today())
    return {"week_start": week_start.isoformat(), "reps": week_setup(db, week_start, SETUP_DAYS)}


class WorkDayBody(BaseModel):
    """Off, or working with these hours (null = the rep's standard hours)."""

    working: bool
    start: time | None = None
    end: time | None = None


@router.put("/reps/{rep_id}/week/{day}")
def put_work_day(rep_id: int, day: date, body: WorkDayBody, db: Session = Depends(get_db)) -> dict:
    try:
        set_work_day(db, rep_id, day, body.working, body.start, body.end)
    except RepNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvalidWorkDayError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return get_week_setup(day, db)


@router.delete("/reps/{rep_id}/week/{day}")
def delete_work_day(rep_id: int, day: date, db: Session = Depends(get_db)) -> dict:
    """Back to the rep's standard week for `day`."""
    try:
        clear_work_day(db, rep_id, day)
    except RepNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return get_week_setup(day, db)


@router.get("/reps/performance")
def get_rep_performance(
    lookback_days: int = Query(LOOKBACK_DAYS, ge=1, le=365),
    db: Session = Depends(get_db),
) -> list[dict]:
    return rep_performance(db, lookback_days=lookback_days)
