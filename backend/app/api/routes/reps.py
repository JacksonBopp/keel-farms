from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.services.reps import list_reps

router = APIRouter()


@router.get("/reps")
def get_reps(db: Session = Depends(get_db)) -> list[dict]:
    return list_reps(db)
