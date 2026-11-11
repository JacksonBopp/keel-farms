from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.services.recommendation import LOOKBACK_DAYS, period_bounds, recommend_daily_assignments

router = APIRouter()


@router.get("/recommendations/accounts")
def get_account_recommendations(
    lookback_days: int = Query(LOOKBACK_DAYS, ge=1, le=365),
    start: date | None = None,
    end: date | None = None,
    db: Session = Depends(get_db),
) -> list[dict]:
    """The dashboard's accounts for a period: the last `lookback_days` of
    data, or `start` to `end` (S-5.4)."""
    try:
        return recommend_daily_assignments(db, lookback_days=lookback_days, start=start, end=end)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/recommendations/period")
def get_period(
    lookback_days: int = Query(LOOKBACK_DAYS, ge=1, le=365),
    start: date | None = None,
    end: date | None = None,
    db: Session = Depends(get_db),
) -> dict:
    """The days the dashboard's figures cover, and the last day of data."""
    try:
        first, last, data_through = period_bounds(db, lookback_days=lookback_days, start=start, end=end)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"start": first.isoformat(), "end": last.isoformat(), "data_through": data_through.isoformat()}
