from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.services.prospecting import score_prospects

router = APIRouter()


@router.get("/prospects")
def get_prospects(db: Session = Depends(get_db)) -> JSONResponse:
    # Thousands of plain dicts -- skip FastAPI's per-item response
    # validation, which costs more than scoring them.
    return JSONResponse(score_prospects(db))
