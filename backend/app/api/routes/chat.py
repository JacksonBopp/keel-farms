import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.services.chat import DEFAULT_QUESTION, generate_summary

router = APIRouter()


@router.get("/chat/summary")
def get_chat_summary(question: str | None = Query(None), db: Session = Depends(get_db)) -> dict:
    try:
        answer = generate_summary(db, question=question)
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "Local LLM (Ollama) isn't reachable. Make sure it's running "
                "(docker compose up -d) and the model is pulled -- see README."
            ),
        ) from exc

    return {"question": question or DEFAULT_QUESTION, "answer": answer}
