"""Account grades in the sponsor's own terms: A / B / C / D.

The sponsor already grades accounts by hand in their "2026 Route
Optimization" sheet -- A = Weekly / Grow, B = Bi-Weekly / Maintain, C =
Monthly / Monitor, D = Call Only or Drop. This reproduces that judgment
from data so it stays current as visits come in, in the vocabulary their
managers already use.

Calibration (against the 283 accounts in their sheet that match a
Mobisoft account): grading on average monthly sales over the last 150
days, with the thresholds below, agrees with the sponsor's grade exactly
74% of the time and within one grade 96% of the time. Fitted on half the
accounts and checked on the other half, it held at 72% / 96%, so the
thresholds aren't just memorizing the sheet. Their sheet was a snapshot
from earlier in the season, so an exact match on every account isn't
possible. Reproduce with `python -m app.db.compare_sponsor_grades`.

D splits into two actions the same way the sponsor's sheet does: an
account that sold meaningfully last year but has fallen to D is "Drop"
(their D/Drop accounts had a median of $1,158 in 2025 sales); one that was
always small is "Call Only" (median $180). Neither gets a standing route
stop. Brand-new accounts with no visits aren't graded at all -- they stay
"visit now" so a new store is never dropped before it's been worked.
"""

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Account, MonthlySales

GRADE_LOOKBACK_DAYS = 150
DAYS_PER_MONTH = 30.44
# Minimum average monthly sales for each grade; anything below C is D.
GRADE_THRESHOLDS: tuple[tuple[str, float], ...] = (("A", 400.0), ("B", 240.0), ("C", 60.0))
# A D account with at least this much last-year (QuickBooks) revenue has
# fallen off rather than always being small -- the sponsor's "Drop".
DROP_LAST_YEAR_SALES = 500.0

# grade -> (action, service frequency, visit interval in days)
GRADE_PLAYBOOK: dict[str, tuple[str, str, int | None]] = {
    "A": ("Grow", "Weekly", 7),
    "B": ("Maintain", "Bi-Weekly", 14),
    "C": ("Monitor", "Monthly", 30),
}
GRADE_ORDER = ["A", "B", "C", "D"]


@dataclass(frozen=True)
class AccountGrade:
    grade: str | None  # None for a brand-new account with no visits yet
    action: str  # Grow | Maintain | Monitor | Call Only | Drop | New account
    service_frequency: str  # Weekly | Bi-Weekly | Monthly | Call Only | Drop | Visit now
    interval_days: int | None  # None = no standing route stop
    monthly_sales: float
    reason: str


def sales_by_account_for_year(db: Session, year: int) -> dict[int, float]:
    """Total QuickBooks revenue per account for one calendar year. Mobisoft
    only covers the current year, so this is where "last year" comes from --
    the same comparison the sponsor writes by hand in their route sheet
    notes ("$3,803 last year").
    """
    rows = db.execute(
        select(MonthlySales.account_id, func.sum(MonthlySales.amount))
        .where(MonthlySales.year == year, MonthlySales.account_id.is_not(None))
        .group_by(MonthlySales.account_id)
    ).all()
    return {account_id: round(total, 2) for account_id, total in rows}


def _band(letter: str) -> str:
    floors = dict(GRADE_THRESHOLDS)
    if letter == "A":
        return f"${floors['A']:,.0f}+/month"
    upper = GRADE_ORDER[GRADE_ORDER.index(letter) - 1]
    if letter == "D":
        return f"under ${floors['C']:,.0f}/month"
    return f"${floors[letter]:,.0f}-{floors[upper] - 1:,.0f}/month"


def _monthly_sales(account: Account, as_of: date) -> float:
    since = as_of - timedelta(days=GRADE_LOOKBACK_DAYS)
    window_sales = sum(v.sale_amount for v in account.visits if since < v.visit_date <= as_of)
    return round(window_sales / (GRADE_LOOKBACK_DAYS / DAYS_PER_MONTH), 2)


def grade_account(account: Account, as_of: date, last_year_sales: float | None) -> AccountGrade:
    # A manager's pinned grade (Accounts tab) overrides the computed one
    # entirely, even for a brand-new account with no visits yet -- the
    # measured monthly figure is still shown for context, just not used
    # to pick the letter.
    if account.override_grade:
        letter = account.override_grade
        action, frequency, interval = GRADE_PLAYBOOK.get(letter, ("Call Only", "Call Only", None))
        monthly = _monthly_sales(account, as_of)
        reason = f"Grade {letter}: pinned by a manager, overriding the computed grade."
        return AccountGrade(letter, action, frequency, interval, monthly, reason)

    snapshot = account.route_snapshot
    if snapshot is not None:
        grade = snapshot.source_grade if snapshot.source_grade in GRADE_ORDER else None
        action = snapshot.source_action or {
            "A": "Grow",
            "B": "Maintain",
            "C": "Monitor",
            "D": "Call Only",
        }.get(grade, "Review")
        frequency = snapshot.source_service_frequency or "Visit now"
        lowered = frequency.lower()
        # Checked before "weekly", which "bi-weekly" also contains.
        if "bi-weekly" in lowered or "biweekly" in lowered:
            interval = 14
        elif "weekly" in lowered:
            interval = 7
        elif "monthly" in lowered:
            interval = 30
        elif "3 weeks" in lowered:
            interval = 21
        elif "3-4 weeks" in lowered:
            interval = 28
        else:
            interval = None
        if lowered.startswith(("call only", "drop")):
            interval = None
        monthly = round(snapshot.sales_frequency_per_month, 2)
        reason = (
            f"Imported route snapshot: Grade {grade or 'ungraded'}, "
            f"${monthly:,.0f}/month, {frequency.lower()} visits."
        )
        return AccountGrade(grade, action, frequency, interval, monthly, reason)

    if not account.visits:
        return AccountGrade(None, "New account", "Visit now", None, 0.0, "New account with no visits yet -- visit to set a baseline.")

    monthly = _monthly_sales(account, as_of)
    letter = next((grade for grade, floor in GRADE_THRESHOLDS if monthly >= floor), "D")
    last_year_note = f" Last year: ${last_year_sales:,.0f}." if last_year_sales else ""
    measured = f"${monthly:,.0f}/month over the last 5 months ({letter} is {_band(letter)})"

    if letter in GRADE_PLAYBOOK:
        action, frequency, interval = GRADE_PLAYBOOK[letter]
        reason = f"Grade {letter}: {measured} -- {frequency.lower()} visits.{last_year_note}"
        return AccountGrade(letter, action, frequency, interval, monthly, reason)

    if (last_year_sales or 0) >= DROP_LAST_YEAR_SALES:
        reason = (
            f"Grade D: {measured}, down from ${last_year_sales:,.0f} last year -- "
            "drop from the route; worth a call to find out what changed."
        )
        return AccountGrade("D", "Drop", "Drop", None, monthly, reason)
    reason = f"Grade D: {measured} -- not worth a standing stop; check in by phone.{last_year_note}"
    return AccountGrade("D", "Call Only", "Call Only", None, monthly, reason)


def grade_all_accounts(db: Session, as_of: date) -> dict[int, AccountGrade]:
    last_year = sales_by_account_for_year(db, as_of.year - 1)
    # Visits loaded in one query up front, not one lazy query per account.
    accounts = db.execute(
        select(Account).options(selectinload(Account.visits), selectinload(Account.route_snapshot))
    ).scalars().all()
    return {a.id: grade_account(a, as_of, last_year.get(a.id)) for a in accounts}


def resolve_visit_interval_days(account: Account, grade: AccountGrade) -> int | None:
    """Single source of truth for "how often should this account be
    visited," shared by the recommendations and route generation so the two
    can't drift apart. A manager's pinned interval (Specification 3.2.2)
    always wins -- including over Call Only / Drop, since pinning one is a
    deliberate decision to keep the account on a schedule.
    """
    if account.override_interval_days is not None:
        return account.override_interval_days
    return grade.interval_days
