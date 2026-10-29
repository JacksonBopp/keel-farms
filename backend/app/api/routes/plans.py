from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.services.manager_control import (
    PlanLockedError,
    PlanNotFoundError,
    StopNotFoundError,
    WeekOutOfRangeError,
    add_stop,
    approve_plan,
    get_plan,
    list_weeks,
    open_week,
    remove_stop,
    reopen_plan,
    reoptimize_plan,
    reset_plan,
    restore_stop,
    serialize_plan,
    suggest_week,
    update_stop,
)
from app.services.plan_review import review_plan

router = APIRouter()


class OpenWeekRequest(BaseModel):
    # Any date in the week to open; omitted means this week.
    day: date | None = None


class LegacyCreatePlanRequest(BaseModel):
    as_of: date | None = None
    planning_days: int = 7


class AddStopRequest(BaseModel):
    rep_id: int
    account_id: int
    position: int | None = None
    # The day to drive it; omitted means the rep's lightest work day.
    day_date: date | None = None


class UpdateStopRequest(BaseModel):
    locked: bool | None = None
    position: int | None = None
    # Moves the stop to the end of another day in the same week.
    day_date: date | None = None


def _open(db: Session, day: date | None) -> dict:
    try:
        plan = open_week(db, day)
    except PlanNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except WeekOutOfRangeError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return serialize_plan(db, plan)


def _change(db: Session, action) -> dict:
    """Runs a plan-changing action, mapping its errors to HTTP statuses."""
    try:
        plan = action()
    except (PlanNotFoundError, StopNotFoundError) as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except PlanLockedError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return serialize_plan(db, plan)


@router.post("/plans/week")
def open_week_plan(body: OpenWeekRequest, db: Session = Depends(get_db)) -> dict:
    return _open(db, body.day)


@router.get("/plans/weeks")
def get_plan_weeks(db: Session = Depends(get_db)) -> list[dict]:
    return list_weeks(db)


@router.get("/plans/suggestion")
def get_week_suggestion(day: date | None = None, db: Session = Depends(get_db)) -> dict:
    """The live suggested route for the week containing `day` (default:
    this week) -- not saved. 422 outside this week .. WEEKS_AHEAD_LIMIT.
    """
    try:
        return suggest_week(db, day)
    except WeekOutOfRangeError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@router.post("/plans")
def create_route_plan(body: LegacyCreatePlanRequest, db: Session = Depends(get_db)) -> dict:
    """Kept only so the current Plan tab keeps working until the single
    Routes page replaces it: opens the week containing `as_of` (default
    this week) instead of creating a separate plan. `planning_days` is
    accepted and ignored -- plans are always one week now.
    """
    if body.planning_days <= 0:
        raise HTTPException(status_code=422, detail="planning_days must be positive")
    return _open(db, body.as_of)


@router.get("/plans/{plan_id}")
def get_route_plan(plan_id: int, db: Session = Depends(get_db)) -> dict:
    try:
        plan = get_plan(db, plan_id)
    except PlanNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return serialize_plan(db, plan)


@router.get("/plans/{plan_id}/review")
def get_route_plan_review(plan_id: int, db: Session = Depends(get_db)) -> dict:
    """How the plan's week went: planned stops against the visits Mobisoft
    logged (plan_review)."""
    try:
        plan = get_plan(db, plan_id)
    except PlanNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return review_plan(db, plan)


@router.post("/plans/{plan_id}/stops")
def add_plan_stop(plan_id: int, body: AddStopRequest, db: Session = Depends(get_db)) -> dict:
    return _change(
        db,
        lambda: add_stop(
            db, plan_id, body.rep_id, body.account_id, position=body.position, day_date=body.day_date
        ),
    )


@router.patch("/plans/{plan_id}/stops/{stop_id}")
def update_plan_stop(plan_id: int, stop_id: int, body: UpdateStopRequest, db: Session = Depends(get_db)) -> dict:
    return _change(
        db,
        lambda: update_stop(
            db, plan_id, stop_id, locked=body.locked, position=body.position, day_date=body.day_date
        ),
    )


@router.delete("/plans/{plan_id}/stops/{stop_id}")
def delete_plan_stop(plan_id: int, stop_id: int, db: Session = Depends(get_db)) -> dict:
    return _change(db, lambda: remove_stop(db, plan_id, stop_id))


@router.post("/plans/{plan_id}/stops/{stop_id}/restore")
def restore_plan_stop(plan_id: int, stop_id: int, db: Session = Depends(get_db)) -> dict:
    return _change(db, lambda: restore_stop(db, plan_id, stop_id))


@router.post("/plans/{plan_id}/reoptimize")
def reoptimize_route_plan(plan_id: int, db: Session = Depends(get_db)) -> dict:
    return _change(db, lambda: reoptimize_plan(db, plan_id))


@router.post("/plans/{plan_id}/approve")
def approve_route_plan(plan_id: int, db: Session = Depends(get_db)) -> dict:
    return _change(db, lambda: approve_plan(db, plan_id))


@router.post("/plans/{plan_id}/reopen")
def reopen_route_plan(plan_id: int, db: Session = Depends(get_db)) -> dict:
    return _change(db, lambda: reopen_plan(db, plan_id))


@router.post("/plans/{plan_id}/reset")
def reset_route_plan(plan_id: int, db: Session = Depends(get_db)) -> dict:
    return _change(db, lambda: reset_plan(db, plan_id))
