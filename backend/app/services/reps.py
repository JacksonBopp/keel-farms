"""Rep roster info, including tenure (how long each rep has been with
the company) for the dashboard.
"""

from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Rep

DAYS_PER_YEAR = 365
DAYS_PER_MONTH = 30


def tenure_label(hire_date: date, as_of: date) -> str:
    """Rough, not calendar-accurate, tenure label like "2y 3m" -- good
    enough for a dashboard display, not for payroll/HR calculations.
    """
    days = (as_of - hire_date).days
    years, remainder = divmod(days, DAYS_PER_YEAR)
    months = remainder // DAYS_PER_MONTH

    if years and months:
        return f"{years}y {months}m"
    if years:
        return f"{years}y"
    if months:
        return f"{months}m"
    return f"{days}d"


def list_reps(db: Session, as_of: date | None = None) -> list[dict]:
    as_of = as_of or datetime.now(tz=timezone.utc).date()
    reps = db.execute(select(Rep)).scalars().all()

    return [
        {
            "id": rep.id,
            "name": rep.name,
            "role": rep.role.value if rep.role else None,
            "hire_date": rep.hire_date.isoformat() if rep.hire_date else None,
            "tenure_days": (as_of - rep.hire_date).days if rep.hire_date else None,
            "tenure_label": tenure_label(rep.hire_date, as_of) if rep.hire_date else None,
            "agent_code": rep.agent_code,
            "is_active": rep.is_active,
            "needs_review": rep.needs_review,
        }
        for rep in reps
    ]
