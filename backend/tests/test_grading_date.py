"""Grades are measured on the data, not the calendar (grading.grading_date).

A Mobisoft export is a snapshot. If the newest one ends Sept 9 and nobody
has uploaded since, grading "as of" mid-October would count five empty
weeks as five weeks of no sales: on the real data that demoted 44 accounts,
and the next import would have recorded the drops as "falling fast".
"""

from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import Account, AccountType, ImportBatch, Rep, RepRole, Visit
from app.services.grade_history import record_grades
from app.services.grading import GRADED_IMPORT_SOURCE, grade_all_accounts, grading_date
from app.services.recommendation import recommend_daily_assignments

DATA_ENDS = date(2026, 9, 9)
MONTHS_IN_WINDOW = 150 / 30.44


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False)()
    yield session
    session.close()


def _grade_a_account(db):
    """$500/month over the window, last visited the day the data ends."""
    rep = Rep(name="Rep", role=RepRole.ROUTE_PEDAL)
    account = Account(name="Good Store", account_type=AccountType.LIQUOR_STORE, city="Plant City", rep=rep)
    db.add_all([rep, account])
    db.add(Visit(account=account, rep=rep, visit_date=DATA_ENDS - timedelta(days=140), sale_amount=0.0))
    db.add(Visit(account=account, rep=rep, visit_date=DATA_ENDS, sale_amount=round(500 * MONTHS_IN_WINDOW, 2)))
    db.commit()
    return account


def test_grading_date_never_runs_past_the_data(db):
    _grade_a_account(db)
    assert grading_date(db, DATA_ENDS + timedelta(days=37)) == DATA_ENDS
    assert grading_date(db, DATA_ENDS - timedelta(days=5)) == DATA_ENDS - timedelta(days=5)


def test_grading_date_is_the_given_date_with_no_visits_at_all(db):
    assert grading_date(db, DATA_ENDS) == DATA_ENDS


def test_a_stale_export_does_not_demote_a_good_account(db):
    account = _grade_a_account(db)

    on_data_end = grade_all_accounts(db, DATA_ENDS)[account.id]
    weeks_later = grade_all_accounts(db, DATA_ENDS + timedelta(days=37))[account.id]

    assert on_data_end.grade == weeks_later.grade == "A"


def test_no_drops_are_recorded_while_no_new_data_arrives(db):
    _grade_a_account(db)
    batch = ImportBatch(source=GRADED_IMPORT_SOURCE, filename="x.csv", file_sha256="0" * 64,
                        rows_in_file=0, rows_used=0, rows_left_out=0, visits_added=0)
    db.add(batch)
    db.flush()

    first = record_grades(db, DATA_ENDS, batch)
    a_month_later = record_grades(db, DATA_ENDS + timedelta(days=30), batch)

    assert [row.grade for row in first] == ["A"]
    assert a_month_later == []


def test_accounts_stay_on_the_accounts_tab_when_the_export_is_old(db):
    account = _grade_a_account(db)

    results = recommend_daily_assignments(db, as_of=DATA_ENDS + timedelta(days=120))

    assert [r["account_id"] for r in results] == [account.id]
    assert results[0]["grade"] == "A"
