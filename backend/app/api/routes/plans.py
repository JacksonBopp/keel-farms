from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.services.manager_control import (
    PlanApprovedError,
    PlanNotFoundError,
    StopNotFoundError,
    add_stop,
    approve_plan,
    create_plan,
    get_plan,
    remove_stop,
    reoptimize_plan,
    serialize_plan,
    update_stop,
)

router = APIRouter()


class CreatePlanRequest(BaseModel):
    as_of: date | None = None
    planning_days: int = 7


class AddStopRequest(BaseModel):
    rep_id: int
    account_id: int
    position: int | None = None


class UpdateStopRequest(BaseModel):
    locked: bool | None = None
    position: int | None = None


@router.post("/plans")
def create_route_plan(body: CreatePlanRequest, db: Session = Depends(get_db)) -> dict:
    if body.planning_days <= 0:
        raise HTTPException(status_code=422, detail="planning_days must be positive")
    plan = create_plan(db, as_of=body.as_of, planning_days=body.planning_days)
    return serialize_plan(plan)


@router.get("/plans/{plan_id}")
def get_route_plan(plan_id: int, db: Session = Depends(get_db)) -> dict:
    try:
        plan = get_plan(db, plan_id)
    except PlanNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return serialize_plan(plan)


@router.post("/plans/{plan_id}/stops")
def add_plan_stop(plan_id: int, body: AddStopRequest, db: Session = Depends(get_db)) -> dict:
    try:
        plan = add_stop(db, plan_id, body.rep_id, body.account_id, position=body.position)
    except PlanNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except PlanApprovedError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return serialize_plan(plan)


@router.patch("/plans/{plan_id}/stops/{stop_id}")
def update_plan_stop(plan_id: int, stop_id: int, body: UpdateStopRequest, db: Session = Depends(get_db)) -> dict:
    try:
        plan = update_stop(db, plan_id, stop_id, locked=body.locked, position=body.position)
    except (PlanNotFoundError, StopNotFoundError) as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except PlanApprovedError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return serialize_plan(plan)


@router.delete("/plans/{plan_id}/stops/{stop_id}")
def delete_plan_stop(plan_id: int, stop_id: int, db: Session = Depends(get_db)) -> dict:
    try:
        plan = remove_stop(db, plan_id, stop_id)
    except (PlanNotFoundError, StopNotFoundError) as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except PlanApprovedError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return serialize_plan(plan)


@router.post("/plans/{plan_id}/reoptimize")
def reoptimize_route_plan(plan_id: int, db: Session = Depends(get_db)) -> dict:
    try:
        plan = reoptimize_plan(db, plan_id)
    except PlanNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except PlanApprovedError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return serialize_plan(plan)


@router.post("/plans/{plan_id}/approve")
def approve_route_plan(plan_id: int, db: Session = Depends(get_db)) -> dict:
    try:
        plan = approve_plan(db, plan_id)
    except PlanNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except PlanApprovedError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return serialize_plan(plan)
