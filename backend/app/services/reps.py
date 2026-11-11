"""Rep roster info, including tenure (how long each rep has been with
the company) for the dashboard, and the manager's edits to it.

Reps live in the database (AGENTS D19): the Mobisoft importer creates a
rep "Agent 0005" for an agent code it has never seen, and a manager names
it here. Visits, accounts and plan stops point at the rep by id, so a new
name or role shows everywhere at once, and later imports never change it.
"""

from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.mobisoft_reader import AGENT_CODE_WIDTH
from app.db.models import Rep, RepDayOff, RepRole

DAYS_PER_YEAR = 365
DAYS_PER_MONTH = 30


class RepNotFoundError(Exception):
    pass


class InvalidRepError(Exception):
    """A value that can never be valid (an empty name, an agent code that
    isn't 1-4 digits)."""


class RepConflictError(Exception):
    """A value that clashes with another rep, or with imported data."""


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


def _serialize(rep: Rep, as_of: date) -> dict:
    return {
        "id": rep.id,
        "name": rep.name,
        "role": rep.role.value if rep.role else None,
        "hire_date": rep.hire_date.isoformat() if rep.hire_date else None,
        "tenure_days": (as_of - rep.hire_date).days if rep.hire_date else None,
        "tenure_label": tenure_label(rep.hire_date, as_of) if rep.hire_date else None,
        "agent_code": rep.agent_code,
        "is_active": rep.is_active,
        "needs_review": rep.needs_review,
        # Upcoming days the manager marked the rep unavailable (S-3.10).
        "days_off": sorted(d.day.isoformat() for d in rep.days_off if d.day >= as_of),
        # Active accounts the rep owns -- once the rep has left, these need
        # a new owner (Manage Accounts).
        "active_accounts": sum(1 for a in rep.accounts if a.is_active),
    }


def list_reps(db: Session, as_of: date | None = None) -> list[dict]:
    as_of = as_of or datetime.now(tz=timezone.utc).date()
    reps = db.execute(select(Rep).options(selectinload(Rep.days_off), selectinload(Rep.accounts))).scalars().all()
    return [_serialize(rep, as_of) for rep in reps]


def _clean_name(db: Session, name: str, rep_id: int | None = None) -> str:
    """Names must be unique: routes and plans group stops by rep name, so
    two reps called "Dana" would be drawn as one route."""
    name = name.strip()
    if not name:
        raise InvalidRepError("Name can't be empty")
    for other in db.execute(select(Rep)).scalars():
        if other.id != rep_id and other.name.strip().lower() == name.lower():
            raise RepConflictError(f"Another rep is already called {other.name}")
    return name


def _clean_agent_code(db: Session, code: str) -> str:
    """"5" and "0005" are the same code -- the export drops leading zeros."""
    code = code.strip()
    if not code.isdigit() or len(code) > AGENT_CODE_WIDTH:
        raise InvalidRepError(f"Agent code must be 1 to {AGENT_CODE_WIDTH} digits")
    code = code.zfill(AGENT_CODE_WIDTH)
    owner = db.execute(select(Rep).where(Rep.agent_code == code)).scalar_one_or_none()
    if owner is not None:
        raise RepConflictError(f"Agent code {code} already belongs to {owner.name}")
    return code


def create_rep(
    db: Session,
    name: str,
    role: RepRole | None = None,
    hire_date: date | None = None,
    agent_code: str | None = None,
) -> dict:
    """A rep added by hand -- e.g. a new hire, before their first survey.
    Never required: the importer creates a rep for any new agent code."""
    rep = Rep(
        name=_clean_name(db, name),
        role=role,
        hire_date=hire_date,
        agent_code=_clean_agent_code(db, agent_code) if agent_code else None,
        is_active=True,
        needs_review=False,
    )
    db.add(rep)
    db.commit()
    db.refresh(rep)
    return _serialize(rep, datetime.now(tz=timezone.utc).date())


def update_rep(db: Session, rep_id: int, changes: dict) -> dict:
    """Apply a manager's edits: any of name, role, hire_date, is_active,
    agent_code. Saving any edit counts as the manager having reviewed the
    rep, so it clears needs_review.

    An agent code can be given to a rep that has none, but never changed:
    imported surveys are matched to the rep by it, so changing it would
    leave the old code's next surveys without their rep.

    Marking a rep as left (is_active False) leaves their accounts with
    them until a manager assigns new owners on Manage Accounts, where they
    are listed with a suggested rep (account_management.accounts_needing_rep);
    the next import also moves any the sponsor's route sheet assigns to one
    active rep by name.
    """
    rep = db.get(Rep, rep_id)
    if rep is None:
        raise RepNotFoundError(f"No rep with id {rep_id}")

    if "name" in changes:
        rep.name = _clean_name(db, changes["name"] or "", rep_id)
    if "role" in changes:
        rep.role = changes["role"]
    if "hire_date" in changes:
        rep.hire_date = changes["hire_date"]
    if "is_active" in changes:
        if changes["is_active"] is None:
            raise InvalidRepError("is_active must be true or false")
        rep.is_active = changes["is_active"]
    if "agent_code" in changes:
        code = (changes["agent_code"] or "").strip()
        if rep.agent_code is not None:
            if code.zfill(AGENT_CODE_WIDTH) != rep.agent_code:
                raise RepConflictError(
                    f"{rep.name}'s agent code is {rep.agent_code} and can't be changed -- "
                    "imported surveys are matched to the rep by it"
                )
        elif code:
            rep.agent_code = _clean_agent_code(db, code)
    rep.needs_review = False

    db.commit()
    db.refresh(rep)
    return _serialize(rep, datetime.now(tz=timezone.utc).date())


def set_day_off(db: Session, rep_id: int, day: date, off: bool) -> dict:
    """Mark a rep unavailable on `day`, or available again (S-3.10). Plans
    generated after this give the rep no stops that day; a plan that
    already exists is regenerated with "Reset to suggested". Idempotent."""
    rep = db.get(Rep, rep_id)
    if rep is None:
        raise RepNotFoundError(f"No rep with id {rep_id}")
    existing = next((d for d in rep.days_off if d.day == day), None)
    if off and existing is None:
        rep.days_off.append(RepDayOff(day=day))
    elif not off and existing is not None:
        rep.days_off.remove(existing)
    db.commit()
    db.refresh(rep)
    return _serialize(rep, datetime.now(tz=timezone.utc).date())


def days_off_by_rep(db: Session, start: date, end: date) -> dict[int, set[date]]:
    """rep id -> the days between start and end (inclusive) they are off."""
    rows = db.execute(select(RepDayOff).where(RepDayOff.day >= start, RepDayOff.day <= end)).scalars()
    result: dict[int, set[date]] = {}
    for row in rows:
        result.setdefault(row.rep_id, set()).add(row.day)
    return result
