"""Each account's grade over time (AccountGradeHistory, AGENTS D24).

Grades are worked out live from visits (grading.py), but a drop is only
made after a warning, which needs the grade an account had last -- so
the grade is recorded: after each Mobisoft import (record_grades, inside
the import's transaction, so a preview shows the changes it would make)
and when a manager pins or unpins one (record_manager_grade). A row is
written only when something changed: the grade, or whether the account is
being watched for a drop.
"""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Account, AccountGradeHistory, ImportBatch
from app.services.grading import (
    DROPPED,
    FALLING_FAST,
    WATCHING,
    grade_account,
    grade_all_accounts,
    grading_date,
    latest_grade_states,
    sales_by_account_for_year,
)

FIRST, IMPORT, MANAGER = "first", "import", "manager"


def record_grades(db: Session, as_of: date, batch: ImportBatch | None) -> list[AccountGradeHistory]:
    """Grade every account as of as_of and record each one whose grade or
    watch changed since its last record. Returns the rows written.
    Recorded on the grading date (the end of the data), so a watch's
    "30 days without a visit" counts days of data, not days of waiting
    for the next export."""
    as_of = grading_date(db, as_of)
    states = latest_grade_states(db, as_of=as_of)
    rows = []
    for account_id, grade in grade_all_accounts(db, as_of, states).items():
        previous = states.get(account_id)
        if previous and previous.grade == grade.grade and previous.watching == (grade.flag == WATCHING):
            continue
        rows.append(
            AccountGradeHistory(
                account_id=account_id,
                recorded_on=as_of,
                grade=grade.grade,
                previous_grade=previous.grade if previous else None,
                flag=grade.flag,
                monthly_sales=grade.monthly_sales,
                reason=grade.reason,
                cause=IMPORT if previous else FIRST,
                import_batch_id=batch.id if batch else None,
            )
        )
    db.add_all(rows)
    db.flush()
    return rows


def record_manager_grade(db: Session, account: Account, as_of: date) -> AccountGradeHistory:
    """Record the grade after a manager pinned or unpinned it. Unpinned,
    the account takes the grade its sales measure, without a watch: the
    manager chose to stop overriding it."""
    as_of = grading_date(db, as_of)
    previous = latest_grade_states(db, [account.id], as_of).get(account.id)
    grade = grade_account(account, as_of, sales_by_account_for_year(db, as_of.year - 1).get(account.id))
    reason = grade.reason if account.override_grade else f"Pin removed. {grade.reason}"
    row = AccountGradeHistory(
        account_id=account.id,
        recorded_on=as_of,
        grade=grade.grade,
        previous_grade=previous.grade if previous else None,
        flag=None,
        monthly_sales=grade.monthly_sales,
        reason=reason,
        cause=MANAGER,
    )
    db.add(row)
    db.flush()
    return row


def serialize_entry(row: AccountGradeHistory) -> dict:
    return {
        "id": row.id,
        "account_id": row.account_id,
        "account_name": row.account.name,
        "recorded_on": row.recorded_on.isoformat(),
        "grade": row.grade,
        "previous_grade": row.previous_grade,
        "flag": row.flag,
        "monthly_sales": row.monthly_sales,
        "reason": row.reason,
        "cause": row.cause,
        "import_batch_id": row.import_batch_id,
    }


_FLAG_ORDER = {FALLING_FAST: 0, DROPPED: 1, WATCHING: 2}


def summarize_changes(rows: list[AccountGradeHistory]) -> dict:
    """An import's grade changes for a manager: drops first, then accounts
    now watched, then the rest. An account's first grade isn't a change,
    so those are only counted."""
    changes = sorted(
        (row for row in rows if row.cause != FIRST),
        key=lambda row: (_FLAG_ORDER.get(row.flag, 3), row.account.name),
    )
    return {
        "grade_changes": [serialize_entry(row) for row in changes],
        "graded_first_time": sum(1 for row in rows if row.cause == FIRST),
    }


def account_grade_history(db: Session, account_id: int) -> list[dict] | None:
    """Newest first. None if there's no such account."""
    if db.get(Account, account_id) is None:
        return None
    rows = db.execute(
        select(AccountGradeHistory)
        .where(AccountGradeHistory.account_id == account_id)
        .order_by(AccountGradeHistory.id.desc())
    ).scalars()
    return [serialize_entry(row) for row in rows]


def import_grade_changes(db: Session, batch_id: int) -> dict | None:
    """The grade changes one import recorded. None if there's no such import."""
    if db.get(ImportBatch, batch_id) is None:
        return None
    rows = db.execute(
        select(AccountGradeHistory).where(AccountGradeHistory.import_batch_id == batch_id)
    ).scalars().all()
    return summarize_changes(list(rows))
