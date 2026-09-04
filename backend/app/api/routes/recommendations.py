from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.services.recommendation import LOOKBACK_DAYS, recommend_daily_assignments

router = APIRouter()


@router.get("/recommendations/accounts")
def get_account_recommendations(
    lookback_days: int = Query(LOOKBACK_DAYS, ge=1, le=365),
    db: Session = Depends(get_db),
) -> list[dict]:
    return recommend_daily_assignments(db, lookback_days=lookback_days)
