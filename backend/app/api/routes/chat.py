import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.services.chat import DEFAULT_QUESTION, generate_summary

router = APIRouter()


@router.get("/chat/summary")
def get_chat_summary(
    question: str | None = Query(None),
    rep: str | None = Query(None),
    planning_days: int = Query(7, ge=1, le=90),
    lookback_days: int = Query(90, ge=1, le=365),
    db: Session = Depends(get_db),
) -> dict:
    try:
        answer = generate_summary(
            db,
            question=question,
            rep_filter=rep,
            planning_days=planning_days,
            lookback_days=lookback_days,
        )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "Local LLM (Ollama) isn't reachable. Make sure it's running "
                "(docker compose up -d) and the model is pulled -- see README."
            ),
        ) from exc

    return {"question": question or DEFAULT_QUESTION, "answer": answer}
