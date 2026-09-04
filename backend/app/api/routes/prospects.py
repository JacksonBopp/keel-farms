from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.services.prospecting import score_prospects

router = APIRouter()


@router.get("/prospects")
def get_prospects(db: Session = Depends(get_db)) -> list[dict]:
    return score_prospects(db)
