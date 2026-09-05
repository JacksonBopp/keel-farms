from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.services.activation import suggest_activation_candidates
from app.services.recommendation import LOOKBACK_DAYS

router = APIRouter()


@router.get("/activations")
def get_activation_candidates(
    lookback_days: int = Query(LOOKBACK_DAYS, ge=1, le=365),
    db: Session = Depends(get_db),
) -> list[dict]:
    return suggest_activation_candidates(db, lookback_days=lookback_days)
