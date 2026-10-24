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

`rep_filter`/`planning_days`/`lookback_days` are explicit parameters the
caller sets (matching real UI controls, e.g. the Routes tab's rep/
planning-window selectors) -- deliberately NOT parsed out of the
free-text question by the model itself. A 3B local model guessing at
"give Route Rep 2 a lighter route" is the unreliable version of the
same thing a dropdown does instantly and correctly; asking it to
extract structured parameters isn't worth the risk for something that
becomes an actual operational route plan.
"""

from datetime import date

import httpx
from sqlalchemy.orm import Session

from app.core.config import settings
from app.services.assistant_reference import build_reference
from app.services.grading import GRADE_ORDER, TBD
from app.services.prospecting import score_prospects
from app.services.recommendation import recommend_daily_assignments
from app.services.routing import generate_routes

DEFAULT_QUESTION = "Summarize what needs the manager's attention this week, in plain language."
TOP_N = 5


def _build_context(
    db: Session,
    as_of: date | None = None,
    rep_filter: str | None = None,
    planning_days: int = 7,
    lookback_days: int = 90,
) -> str:
    recommendations = recommend_daily_assignments(db, as_of=as_of, lookback_days=lookback_days)
    routes = generate_routes(db, as_of=as_of, planning_days=planning_days)
    prospects = score_prospects(db, as_of=as_of)

    if rep_filter:
        recommendations = [r for r in recommendations if r["rep_name"] == rep_filter]
        routes = {rep: route for rep, route in routes.items() if rep == rep_filter}

    # "review" (40%+ zero-sale) and "on_demand" (every recent stop zero)
    # are both chronic zero-sale accounts a manager needs to see -- only
    # their recommended handling differs (reduced schedule vs. no
    # standing schedule at all). Group them for this summary.
    needs_attention = [r for r in recommendations if r["recommendation"] in ("review", "on_demand")]
    increase = [r for r in recommendations if r["recommendation"] == "increase_frequency"]
    total_stops_due = sum(len(route["stops"]) for route in routes.values())
    high_potential = [p for p in prospects if p["tier"] == "high_potential"]

    # The reference explains what each grade means; this is the only
    # place the model learns how many accounts are in each.
    by_grade = ", ".join(
        f"{letter}: {sum(1 for r in recommendations if r['grade'] == letter)}" for letter in [*GRADE_ORDER, TBD]
    )

    scope_line = f"Scope: {rep_filter} only" if rep_filter else "Scope: all reps"
    lines = [
        scope_line,
        f"Time window for account performance: last {lookback_days} days",
        f"Planning window for stops due: next {planning_days} days",
        f"Total active accounts in scope: {len(recommendations)}",
        f"Accounts by grade: {by_grade}",
        f"Accounts flagged for review or on-demand only (chronic zero-sale): {len(needs_attention)}",
        f"Accounts recommended for increased visit frequency: {len(increase)}",
        f"Total stops due across reps in scope in the upcoming planning window: {total_stops_due}",
        f"High-potential new prospects identified (not scoped by rep): {len(high_potential)}",
        "",
        # Explicitly framed as a partial example list, not the full count --
        # a small local model asked "how many need review" was seen
        # answering with the length of this list (5) instead of the real
        # total stated above (25) when the list was just labeled
        # "Accounts needing review:". Restating the total here and calling
        # these "examples" fixes that ambiguity.
        (
            f"Example accounts needing attention (showing {min(TOP_N, len(needs_attention))} of "
            f"{len(needs_attention)} total flagged for review or on-demand only):"
        ),
    ]
    lines += [f"- {r['account_name']} ({r['city']}, rep: {r['rep_name']}): {r['reason']}" for r in needs_attention[:TOP_N]]

    lines.append("")
    lines.append(
        f"Example high-potential prospects (showing {min(TOP_N, len(high_potential))} of "
        f"{len(high_potential)} total high-potential prospects):"
    )
    lines += [f"- {p['name']} ({p['city']}): {p['reason']}" for p in high_potential[:TOP_N]]

    return "\n".join(lines)


def generate_summary(
    db: Session,
    question: str | None = None,
    as_of: date | None = None,
    rep_filter: str | None = None,
    planning_days: int = 7,
    lookback_days: int = 90,
) -> str:
    context = _build_context(
        db,
        as_of=as_of,
        rep_filter=rep_filter,
        planning_days=planning_days,
        lookback_days=lookback_days,
    )
    question = question or DEFAULT_QUESTION

    # REFERENCE is standing background (what a grade or a status means);
    # DATA is this moment's numbers. Keeping them apart, and saying which
    # one numbers come from, stops the model quoting a rule's threshold as
    # if it were a result.
    prompt = (
        "You are a helpful assistant for a small wine distributor's sales/delivery "
        "management dashboard. REFERENCE explains the dashboard's terms and rules. "
        "DATA is the current situation. Take every count, account and name from DATA "
        "ONLY -- do not invent numbers, accounts, or names that aren't listed there.\n\n"
        f"REFERENCE:\n{build_reference()}\n\n"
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
