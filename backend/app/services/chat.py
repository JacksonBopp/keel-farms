"""Dashboard summary chatbot, backed by a local LLM (Ollama).

Runs entirely on infrastructure the team controls -- no account/sales
data is ever sent to a third-party AI API. This directly addresses the
data-privacy concerns raised earlier about handling real Keel Farms
data: summaries are generated locally, by a model running in Docker
alongside Postgres, not by an external vendor.

v1 is a single summary endpoint, not a full multi-turn chat -- it
builds a compact text snapshot from the existing recommendation/
routing/prospecting services (all of which already run locally) and
asks the local model to narrate it in plain language. The model only
ever sees the computed summary data below, never raw customer records.
"""

from datetime import date

import httpx
from sqlalchemy.orm import Session

from app.core.config import settings
from app.services.prospecting import score_prospects
from app.services.recommendation import recommend_daily_assignments
from app.services.routing import generate_routes

DEFAULT_QUESTION = "Summarize what needs the manager's attention this week, in plain language."
TOP_N = 5


def _build_context(db: Session, as_of: date | None = None) -> str:
    recommendations = recommend_daily_assignments(db, as_of=as_of)
    routes = generate_routes(db, as_of=as_of)
    prospects = score_prospects(db, as_of=as_of)

    review = [r for r in recommendations if r["recommendation"] == "review"]
    increase = [r for r in recommendations if r["recommendation"] == "increase_frequency"]
    total_stops_due = sum(len(stops) for stops in routes.values())
    high_potential = [p for p in prospects if p["tier"] == "high_potential"]

    lines = [
        f"Total active accounts: {len(recommendations)}",
        f"Accounts flagged for review (chronic zero-sale): {len(review)}",
        f"Accounts recommended for increased visit frequency: {len(increase)}",
        f"Total stops due across all reps in the upcoming planning window: {total_stops_due}",
        f"High-potential new prospects identified: {len(high_potential)}",
        "",
        # Explicitly framed as a partial example list, not the full count --
        # a small local model asked "how many need review" was seen
        # answering with the length of this list (5) instead of the real
        # total stated above (25) when the list was just labeled
        # "Accounts needing review:". Restating the total here and calling
        # these "examples" fixes that ambiguity.
        (
            f"Example accounts needing review (showing {min(TOP_N, len(review))} of "
            f"{len(review)} total flagged for review):"
        ),
    ]
    lines += [f"- {r['account_name']} ({r['city']}, rep: {r['rep_name']}): {r['reason']}" for r in review[:TOP_N]]

    lines.append("")
    lines.append(
        f"Example high-potential prospects (showing {min(TOP_N, len(high_potential))} of "
        f"{len(high_potential)} total high-potential prospects):"
    )
    lines += [f"- {p['name']} ({p['city']}): {p['reason']}" for p in high_potential[:TOP_N]]

    return "\n".join(lines)


def generate_summary(db: Session, question: str | None = None, as_of: date | None = None) -> str:
    context = _build_context(db, as_of=as_of)
    question = question or DEFAULT_QUESTION

    prompt = (
        "You are a helpful assistant for a small wine distributor's sales/delivery "
        "management dashboard. Answer using ONLY the data below -- do not invent "
        "numbers, accounts, or names that aren't listed here.\n\n"
        f"DATA:\n{context}\n\n"
        f"QUESTION: {question}\n\nANSWER:"
    )

    with httpx.Client(timeout=60.0) as client:
        response = client.post(
            f"{settings.ollama_base_url}/api/generate",
            json={"model": settings.ollama_model, "prompt": prompt, "stream": False},
        )
        response.raise_for_status()
        return response.json()["response"].strip()
