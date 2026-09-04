from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.services.routing import generate_routes

router = APIRouter()


@router.get("/routes")
def get_routes(
    planning_days: int = Query(7, ge=1, le=90),
    db: Session = Depends(get_db),
) -> dict[str, list[dict]]:
    return generate_routes(db, planning_days=planning_days)
