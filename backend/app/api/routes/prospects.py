from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.services.prospecting import score_prospects
from app.services.route_prospects import prospects_on_the_way

router = APIRouter()


@router.get("/prospects")
def get_prospects(db: Session = Depends(get_db)) -> JSONResponse:
    # Thousands of plain dicts -- skip FastAPI's per-item response
    # validation, which costs more than scoring them.
    return JSONResponse(score_prospects(db))


class RouteDay(BaseModel):
    key: str = Field(min_length=1, max_length=100)
    # The day's stops in driving order, as [lat, lon]; Keel Farms is added
    # at both ends. Bounded so one request can't ask for unbounded work.
    stops: list[tuple[float, float]] = Field(max_length=60)


class OnTheWayRequest(BaseModel):
    days: list[RouteDay] = Field(max_length=60)


@router.post("/prospects/on-the-way")
def get_prospects_on_the_way(body: OnTheWayRequest, db: Session = Depends(get_db)) -> JSONResponse:
    """The best prospects to drop in on during each day's route, for a few
    extra miles at most (route_prospects)."""
    days = [(day.key, list(day.stops)) for day in body.days]
    return JSONResponse(prospects_on_the_way(score_prospects(db), days))
