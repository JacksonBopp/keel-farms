from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.services.rep_performance import LOOKBACK_DAYS, rep_performance
from app.services.reps import list_reps

router = APIRouter()


@router.get("/reps")
def get_reps(db: Session = Depends(get_db)) -> list[dict]:
    return list_reps(db)


@router.get("/reps/performance")
def get_rep_performance(
    lookback_days: int = Query(LOOKBACK_DAYS, ge=1, le=365),
    db: Session = Depends(get_db),
) -> list[dict]:
    return rep_performance(db, lookback_days=lookback_days)
