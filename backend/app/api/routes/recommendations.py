from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.services.recommendation import recommend_daily_assignments

router = APIRouter()


@router.get("/recommendations/accounts")
def get_account_recommendations(db: Session = Depends(get_db)) -> list[dict]:
    return recommend_daily_assignments(db)
