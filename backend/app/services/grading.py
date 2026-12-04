"""Account grades in the sponsor's own terms: A / B / C / D.

The sponsor already grades accounts by hand in their "2026 Route
Optimization" sheet -- A = Weekly / Grow, B = Bi-Weekly / Maintain, C =
Monthly / Monitor, D = Call Only or Drop. This reproduces that judgment
from data so it stays current as visits come in, in the vocabulary their
managers already use. Call Only and Drop are D's actions; its cadence is
On-Demand (S-2.3), with no interval.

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
stop.

New accounts (AGENTS D24) are graded "TBD" for their first 60 days,
counted from their first visit -- every Mobisoft export is the full
history, so that date holds however and whenever the data was loaded.
Their visits come every 14 days if they ordered on the first visit and
every 30 if they didn't: in the 2026 export, 26 of 36 new accounts that
ordered on their first visit became C or better, while 119 of 134 that
didn't ended at D. An account with no visits at all stays "visit now".
After 60 days, an account younger than the window is graded on its sales
over its real age, not the full window.

Grades come from the account's own visits. The sponsor's route sheet is a
dated snapshot of their hand-made grades, not a source of grades (D24).

A better grade takes effect at once, but a worse one is watched first
(D24), so one slow month doesn't cost a good account its grade: an
account just under its grade's cutoff (by no more than the watch margin,
10%) keeps its grade, flagged "watching", and drops only if it's still
under after its next visit, or after 30 days with no visit ("dropped").
Further under than that, it drops at once ("falling fast"). This needs
the grade the account had last -- the latest row of its grade history
(AccountGradeHistory, written by grade_history.py after each import).

The cutoffs and periods live in grading_policy.json.
"""

import json
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Account, AccountGradeHistory, ImportBatch, MonthlySales, Visit

POLICY_PATH = Path(__file__).with_name("grading_policy.json")


@dataclass(frozen=True)
class GradingPolicy:
    window_days: int
    # Minimum average monthly sales for each grade, best first; below C is D.
    thresholds: tuple[tuple[str, float], ...]
    # Days between visits for each graded letter; D has no standing stop.
    grade_intervals: tuple[tuple[str, int], ...]
    # A D account with at least this much last-year (QuickBooks) revenue
    # has fallen off rather than always being small -- the sponsor's "Drop".
    drop_last_year_sales: float
    new_account_days: int
    new_interval_ordered: int
    new_interval_no_order: int
    # How far under its cutoff an account may fall and still be watched
    # rather than demoted at once (0.10 = 10%), and for how long without a
    # visit before a watched account drops.
    watch_margin: float
    watch_days: int

    @classmethod
    def load(cls, path: Path = POLICY_PATH) -> "GradingPolicy":
        config = json.loads(path.read_text(encoding="utf-8"))
        floors = config["monthly_sales_floors"]
        grade_intervals = config["grade_visit_interval_days"]
        intervals = config["new_account_visit_interval_days"]
        demotion = config["demotion"]
        return cls(
            window_days=int(config["window_days"]),
            thresholds=tuple((letter, float(floors[letter])) for letter in ("A", "B", "C")),
            grade_intervals=tuple((letter, int(grade_intervals[letter])) for letter in ("A", "B", "C")),
            drop_last_year_sales=float(config["drop_if_last_year_sales_at_least"]),
            new_account_days=int(config["new_account_days"]),
            new_interval_ordered=int(intervals["ordered_on_first_visit"]),
            new_interval_no_order=int(intervals["no_order_on_first_visit"]),
            watch_margin=float(demotion["watch_margin"]),
            watch_days=int(demotion["watch_days_without_visit"]),
        )


POLICY = GradingPolicy.load()
GRADE_LOOKBACK_DAYS = POLICY.window_days
DAYS_PER_MONTH = 30.44
GRADE_THRESHOLDS = POLICY.thresholds
DROP_LAST_YEAR_SALES = POLICY.drop_last_year_sales
# A new account's grade until it has NEW_ACCOUNT_DAYS of history.
TBD = "TBD"

FREQUENCY_LABELS = {7: "Weekly", 14: "Bi-Weekly", 30: "Monthly"}


def frequency_label(interval_days: int) -> str:
    """'Weekly' for 7 days, 'Every 10 days' for an interval without a name."""
    return FREQUENCY_LABELS.get(interval_days, f"Every {interval_days} days")


# grade -> (action, service frequency, visit interval in days). The
# intervals come from grading_policy.json (S-N6.3).
_ACTIONS = {"A": "Grow", "B": "Maintain", "C": "Monitor"}
GRADE_PLAYBOOK: dict[str, tuple[str, str, int | None]] = {
    letter: (_ACTIONS[letter], frequency_label(days), days) for letter, days in POLICY.grade_intervals
}
# D's cadence (S-2.3): no interval and never due. Its action is Call Only
# or Drop.
ON_DEMAND = "On-Demand"
# The letters a grade can be measured as (and a manager can pin) -- TBD isn't one.
GRADE_ORDER = ["A", "B", "C", "D"]

# Flags on a grade (see the module docstring).
WATCHING = "watching"
DROPPED = "dropped"
FALLING_FAST = "falling_fast"
# The import whose drops still show as flags is the latest of this source
# (import_mobisoft.IMPORT_SOURCE -- the import that records grades).
GRADED_IMPORT_SOURCE = "mobisoft_surveys"


@dataclass(frozen=True)
class AccountGrade:
    grade: str  # A | B | C | D | TBD (a new account -- see the module docstring)
    action: str  # Grow | Maintain | Monitor | Call Only | Drop | New account
    service_frequency: str  # Weekly | Bi-Weekly | Monthly | On-Demand | Visit now | Every N days
    interval_days: int | None  # None = no standing route stop
    monthly_sales: float
    reason: str
    # WATCHING, DROPPED, FALLING_FAST or None. A drop stays flagged until
    # the import after the one that recorded it.
    flag: str | None = None


@dataclass(frozen=True)
class GradeState:
    """An account's last recorded grade (its latest AccountGradeHistory row)."""

    grade: str
    flag: str | None
    recorded_on: date
    # Recorded by the latest import, so a drop it recorded is still news.
    from_latest_import: bool = False

    @property
    def watching(self) -> bool:
        return self.flag == WATCHING


def latest_grade_states(
    db: Session, account_ids: list[int] | None = None, as_of: date | None = None
) -> dict[int, GradeState]:
    """Each account's last recorded grade -- the last one on or before
    as_of when given, so grading a past day never compares against a
    grade recorded after it."""
    latest = select(func.max(AccountGradeHistory.id)).group_by(AccountGradeHistory.account_id)
    if as_of is not None:
        latest = latest.where(AccountGradeHistory.recorded_on <= as_of)
    if account_ids is not None:
        latest = latest.where(AccountGradeHistory.account_id.in_(account_ids))
    rows = db.execute(select(AccountGradeHistory).where(AccountGradeHistory.id.in_(latest))).scalars()
    latest_import = db.execute(
        select(func.max(ImportBatch.id)).where(ImportBatch.source == GRADED_IMPORT_SOURCE)
    ).scalar()
    return {
        row.account_id: GradeState(
            row.grade, row.flag, row.recorded_on, row.import_batch_id is not None and row.import_batch_id == latest_import
        )
        for row in rows
    }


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


def _monthly_sales(
    account: Account, as_of: date, days: int = GRADE_LOOKBACK_DAYS, per_days: int | None = None
) -> float:
    """Average monthly sales over the `days` days ending on as_of, spread over
    `per_days` days when given (a new account's age; see _measured_grade)."""
    since = as_of - timedelta(days=days)
    window_sales = sum(v.sale_amount for v in account.visits if since < v.visit_date <= as_of)
    return round(window_sales / ((per_days or days) / DAYS_PER_MONTH), 2)


def _new_account_grade(account: Account, first: date, age: int, as_of: date, last_year_sales: float | None) -> AccountGrade:
    ordered = any(v.sale_amount > 0 for v in account.visits if v.visit_date == first)
    interval = POLICY.new_interval_ordered if ordered else POLICY.new_interval_no_order
    frequency = frequency_label(interval)
    # At least a month in the denominator, so one opening order isn't shown
    # as a huge monthly rate. For context only -- it doesn't set the grade.
    monthly = _monthly_sales(account, as_of, max(age + 1, 30))
    returning = f" Returning customer: ${last_year_sales:,.0f} in QuickBooks last year." if last_year_sales else ""
    reason = (
        f"New account, first visited {age} day(s) ago -- graded after {POLICY.new_account_days} days. "
        f"{'Ordered' if ordered else 'No order'} on the first visit, so visits every {interval} days.{returning}"
    )
    return AccountGrade(TBD, "New account", frequency, interval, monthly, reason)


def grade_account(
    account: Account, as_of: date, last_year_sales: float | None, previous: GradeState | None = None
) -> AccountGrade:
    """The account's grade on as_of. `previous` is its last recorded grade:
    without one, the grade is simply what its sales measure."""
    # A manager's pinned grade (Accounts tab) overrides the computed one
    # entirely, even for a brand-new account with no visits yet -- the
    # measured monthly figure is still shown for context, just not used
    # to pick the letter. Its reason states that figure and the pinned
    # letter's band, as every grade's does (S-6.1).
    if account.override_grade:
        letter = account.override_grade
        action, frequency, interval = GRADE_PLAYBOOK.get(letter, ("Call Only", ON_DEMAND, None))
        monthly = _monthly_sales(account, as_of)
        reason = (
            f"Grade {letter}: pinned by a manager, overriding the computed grade -- "
            f"${monthly:,.0f}/month over the last 5 months ({letter} is {_band(letter)})."
        )
        return AccountGrade(letter, action, frequency, interval, monthly, reason)
    return _after_previous(account, _measured_grade(account, as_of, last_year_sales), previous, as_of)


def _measured_grade(account: Account, as_of: date, last_year_sales: float | None) -> AccountGrade:
    visit_dates = [v.visit_date for v in account.visits if v.visit_date <= as_of]
    if not visit_dates:
        return AccountGrade(TBD, "New account", "Visit now", None, 0.0, "New account with no visits yet -- visit to set a baseline.")
    first = min(visit_dates)
    age = (as_of - first).days
    # "First visit" is the first one in the Mobisoft export, which only goes
    # back to early 2026 -- a customer who bought last year (QuickBooks)
    # isn't new, just recently visited again, so it's graded normally.
    returning = bool(last_year_sales)
    if age < POLICY.new_account_days and not returning:
        return _new_account_grade(account, first, age, as_of, last_year_sales)

    # A genuinely new account younger than the window is measured over its
    # real age (S-2.1: 90 days for a first visit 90 days ago), so the months
    # before it existed don't count as months of no sales. Its sales window
    # still reaches back to the first visit's day, so that sale counts. A
    # returning customer was around all along: full window.
    days = GRADE_LOOKBACK_DAYS if returning else min(GRADE_LOOKBACK_DAYS, age)
    window = days if days == GRADE_LOOKBACK_DAYS else age + 1
    monthly = _monthly_sales(account, as_of, window, per_days=days)
    letter = next((grade for grade, floor in GRADE_THRESHOLDS if monthly >= floor), "D")
    last_year_note = f" Last year: ${last_year_sales:,.0f}." if last_year_sales else ""
    period = "the last 5 months" if days == GRADE_LOOKBACK_DAYS else f"its {days} days since the first visit"
    measured = f"${monthly:,.0f}/month over {period} ({letter} is {_band(letter)})"

    if letter in GRADE_PLAYBOOK:
        action, frequency, interval = GRADE_PLAYBOOK[letter]
        reason = f"Grade {letter}: {measured} -- {frequency.lower()} visits.{last_year_note}"
        return AccountGrade(letter, action, frequency, interval, monthly, reason)

    if (last_year_sales or 0) >= POLICY.drop_last_year_sales:
        reason = (
            f"Grade D: {measured}, down from ${last_year_sales:,.0f} last year -- "
            "drop from the route; worth a call to find out what changed."
        )
        return AccountGrade("D", "Drop", ON_DEMAND, None, monthly, reason)
    reason = f"Grade D: {measured} -- not worth a standing stop; check in by phone.{last_year_note}"
    return AccountGrade("D", "Call Only", ON_DEMAND, None, monthly, reason)


def _after_previous(account: Account, measured: AccountGrade, previous: GradeState | None, as_of: date) -> AccountGrade:
    """Promote at once; watch a small drop before demoting (module docstring)."""
    if previous is None or previous.grade not in GRADE_ORDER or measured.grade == TBD:
        return measured
    held = previous.grade
    if measured.grade == held:
        # At its grade (again) -- a watch ends; a drop the latest import
        # recorded is still flagged.
        recent_drop = previous.flag in (DROPPED, FALLING_FAST) and previous.from_latest_import
        return replace(measured, flag=previous.flag if recent_drop else None)
    if GRADE_ORDER.index(measured.grade) < GRADE_ORDER.index(held):
        return measured

    floor = dict(GRADE_THRESHOLDS)[held]
    shortfall = 1 - measured.monthly_sales / floor
    if shortfall > POLICY.watch_margin:
        reason = f"Down from {held}, {shortfall:.0%} under its ${floor:,.0f}/month cutoff -- dropped at once. {measured.reason}"
        return replace(measured, flag=FALLING_FAST, reason=reason)

    watch_start = previous.recorded_on if previous.watching else as_of
    visited = any(watch_start < v.visit_date <= as_of for v in account.visits)
    waited = (as_of - watch_start).days
    if previous.watching and (visited or waited >= POLICY.watch_days):
        why = "still under its cutoff after the next visit" if visited else f"no visit in {waited} days"
        reason = f"Down from {held}: watched since {watch_start:%b} {watch_start.day}, {why}. {measured.reason}"
        return replace(measured, flag=DROPPED, reason=reason)

    action, frequency, interval = GRADE_PLAYBOOK[held]
    deadline = watch_start + timedelta(days=POLICY.watch_days)
    reason = (
        f"Grade {held}, watching: ${measured.monthly_sales:,.0f}/month is {shortfall:.0%} under {held}'s "
        f"${floor:,.0f} cutoff ({held} is {_band(held)}). Kept at {held} for now -- it drops to "
        f"{measured.grade} if still under after the next visit, or on {deadline:%b} {deadline.day} "
        "if there's no visit by then."
    )
    return AccountGrade(held, action, frequency, interval, measured.monthly_sales, reason, WATCHING)


def grading_date(db: Session, as_of: date) -> date:
    """The day grades are measured on: as_of, but never past the latest
    visit in the data. A Mobisoft export is a snapshot -- if the newest
    one ends Sept 9, grading "as of" Oct 16 would count five empty weeks
    as five weeks of no sales and quietly demote good accounts (44 of
    them on the real data). Due dates still use the real calendar; only
    the measurement waits for the data."""
    latest = db.execute(select(func.max(Visit.visit_date))).scalar()
    return min(as_of, latest) if latest else as_of


def grade_all_accounts(db: Session, as_of: date, states: dict[int, GradeState] | None = None) -> dict[int, AccountGrade]:
    """Every account's grade, each compared with its last recorded grade
    (`states`, read from the grade history unless given). Measured on
    grading_date(), not past the end of the data."""
    as_of = grading_date(db, as_of)
    last_year = sales_by_account_for_year(db, as_of.year - 1)
    if states is None:
        states = latest_grade_states(db, as_of=as_of)
    # Visits loaded in one query up front, not one lazy query per account.
    accounts = db.execute(select(Account).options(selectinload(Account.visits))).scalars().all()
    return {a.id: grade_account(a, as_of, last_year.get(a.id), states.get(a.id)) for a in accounts}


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
