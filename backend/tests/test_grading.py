"""Sponsor-calibrated A/B/C/D grades (grading.py)."""

from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.base import Base
from app.db.models import Account, AccountType, MonthlySales, Rep, RepRole, RouteSnapshot, Visit
from app.services.grading import grade_account, grade_all_accounts, resolve_visit_interval_days
from app.services.routing import generate_routes

TODAY = date(2026, 9, 3)
MONTHS_IN_WINDOW = 150 / 30.44


@pytest.fixture(autouse=True)
def _force_haversine_fallback(monkeypatch):
    monkeypatch.setattr("app.services.routing.is_osrm_available", lambda: False)


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _account(db, monthly_sales, last_year_sales=None, days_ago=10, name="Store"):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL)
    account = Account(
        name=name, account_type=AccountType.LIQUOR_STORE, city="Plant City",
        latitude=HOME_BASE_LAT, longitude=HOME_BASE_LON, rep=rep,
    )
    db.add_all([rep, account])
    db.flush()
    db.add(Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=days_ago),
                 sale_amount=round(monthly_sales * MONTHS_IN_WINDOW, 2)))
    if last_year_sales is not None:
        db.add(MonthlySales(account=account, customer_name=name, year=TODAY.year - 1, month=3, amount=last_year_sales))
    db.commit()
    return account


@pytest.mark.parametrize(
    ("monthly", "grade", "action", "interval"),
    [
        (450, "A", "Grow", 7),
        (400, "A", "Grow", 7),
        (300, "B", "Maintain", 14),
        (100, "C", "Monitor", 30),
        (20, "D", "Call Only", None),
    ],
)
def test_grade_bands_follow_the_sponsor_playbook(db_session, monthly, grade, action, interval):
    account = _account(db_session, monthly)

    result = grade_all_accounts(db_session, TODAY)[account.id]

    assert (result.grade, result.action, result.interval_days) == (grade, action, interval)


def test_a_fallen_off_account_is_drop_not_call_only(db_session):
    account = _account(db_session, monthly_sales=20, last_year_sales=1500)

    result = grade_all_accounts(db_session, TODAY)[account.id]

    assert (result.grade, result.action) == ("D", "Drop")
    assert "down from $1,500 last year" in result.reason


def test_reason_names_the_grade_band_and_last_year(db_session):
    account = _account(db_session, monthly_sales=300, last_year_sales=3803)

    reason = grade_all_accounts(db_session, TODAY)[account.id].reason

    assert reason.startswith("Grade B: $300/month")
    assert "B is $240-399/month" in reason
    assert "Last year: $3,803." in reason


def test_sales_older_than_the_grading_window_do_not_count(db_session):
    account = _account(db_session, monthly_sales=1000, days_ago=200)

    assert grade_all_accounts(db_session, TODAY)[account.id].grade == "D"


def test_new_account_without_visits_is_not_graded():
    account = Account(name="Brand New", account_type=AccountType.BAR, city="Dover", rep_id=1)

    result = grade_account(account, TODAY, None)

    assert result.grade is None
    assert result.action == "New account"


@pytest.mark.parametrize(
    ("frequency", "interval"),
    [("Weekly", 7), ("Bi-Weekly", 14), ("Biweekly", 14), ("Monthly", 30), ("Every 3 weeks", 21), ("Call Only", None)],
)
def test_imported_route_sheet_frequency_maps_to_its_interval(frequency, interval):
    account = Account(name="Imported", account_type=AccountType.BAR, city="Dover", rep_id=1)
    account.route_snapshot = RouteSnapshot(
        source_file="sheet.csv", source_grade="B", source_service_frequency=frequency, sales_frequency_per_month=300.0
    )

    assert grade_account(account, TODAY, None).interval_days == interval


def test_pinned_interval_overrides_call_only(db_session):
    account = _account(db_session, monthly_sales=20)
    account.override_interval_days = 21

    grade = grade_all_accounts(db_session, TODAY)[account.id]

    assert resolve_visit_interval_days(account, grade) == 21


def test_call_only_accounts_stay_off_routes(db_session):
    _account(db_session, monthly_sales=20, days_ago=60)

    assert generate_routes(db_session, as_of=TODAY) == {}


def test_route_stops_carry_their_grade(db_session):
    _account(db_session, monthly_sales=450, days_ago=10)

    stop = generate_routes(db_session, as_of=TODAY)["Test Rep"]["stops"][0]

    assert (stop["grade"], stop["grade_action"]) == ("A", "Grow")
