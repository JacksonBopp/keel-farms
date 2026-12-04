"""Sponsor-calibrated A/B/C/D grades (grading.py)."""

from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.base import Base
from app.db.models import Account, AccountType, MonthlySales, Rep, RepRole, RouteSnapshot, Visit
from app.services.grading import (
    GRADE_ORDER,
    grade_account,
    grade_all_accounts,
    resolve_visit_interval_days,
)
from app.services.routing import generate_routes

# Grading rules are tested on the exact date given (see conftest.grade_on_as_of).
pytestmark = pytest.mark.usefixtures("grade_on_as_of")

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
    # First visited over 150 days ago with no order (an established account,
    # SRS DS-2): past the first 60 days (a new account is graded TBD) and
    # measured over the full grading window, not its age.
    db.add(Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=151), sale_amount=0.0))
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
        # Each floor in grading_policy.json, exactly on it and a cent under.
        (400, "A", "Grow", 7),
        (399.99, "B", "Maintain", 14),
        (300, "B", "Maintain", 14),
        (240, "B", "Maintain", 14),
        (239.99, "C", "Monitor", 30),
        (100, "C", "Monitor", 30),
        (60, "C", "Monitor", 30),
        (59.99, "D", "Call Only", None),
        (20, "D", "Call Only", None),
    ],
)
def test_grade_bands_follow_the_sponsor_playbook(db_session, monthly, grade, action, interval):
    account = _account(db_session, monthly)

    result = grade_all_accounts(db_session, TODAY)[account.id]

    assert (result.grade, result.action, result.interval_days) == (grade, action, interval)


@pytest.mark.parametrize(
    ("monthly", "grade", "cadence", "interval"),
    [
        (450, "A", "Weekly", 7),
        (300, "B", "Bi-Weekly", 14),
        (100, "C", "Monthly", 30),
        (30, "D", "On-Demand", None),
    ],
)
def test_each_grade_has_its_cadence(db_session, monthly, grade, cadence, interval):
    """AC-2.3.1: A Weekly, B Bi-weekly, C Monthly, D On-Demand (no interval)."""
    account = _account(db_session, monthly)

    result = grade_all_accounts(db_session, TODAY)[account.id]

    assert (result.grade, result.service_frequency, result.interval_days) == (grade, cadence, interval)


def test_a_fallen_off_account_is_drop_not_call_only(db_session):
    account = _account(db_session, monthly_sales=20, last_year_sales=1500)

    result = grade_all_accounts(db_session, TODAY)[account.id]

    assert (result.grade, result.action) == ("D", "Drop")
    assert "down from $1,500 last year" in result.reason
    # Drop is the sponsor's action; the cadence is still On-Demand (S-2.3).
    assert (result.service_frequency, result.interval_days) == ("On-Demand", None)


def test_a_pinned_d_is_call_only_on_demand(db_session):
    account = _account(db_session, monthly_sales=450)
    account.override_grade = "D"
    db_session.commit()

    result = grade_all_accounts(db_session, TODAY)[account.id]

    assert (result.grade, result.action, result.service_frequency, result.interval_days) == (
        "D", "Call Only", "On-Demand", None,
    )


def test_reason_names_the_grade_band_and_last_year(db_session):
    account = _account(db_session, monthly_sales=300, last_year_sales=3803)

    reason = grade_all_accounts(db_session, TODAY)[account.id].reason

    assert reason.startswith("Grade B: $300/month")
    assert "B is $240-399/month" in reason
    assert "Last year: $3,803." in reason


def test_sales_older_than_the_grading_window_do_not_count(db_session):
    account = _account(db_session, monthly_sales=1000, days_ago=200)

    assert grade_all_accounts(db_session, TODAY)[account.id].grade == "D"


def test_an_account_with_no_visits_is_tbd_and_visited_now():
    account = Account(name="Brand New", account_type=AccountType.BAR, city="Dover", rep_id=1)

    result = grade_account(account, TODAY, None)

    assert (result.grade, result.action, result.service_frequency, result.interval_days) == (
        "TBD", "New account", "Visit now", None,
    )


def _new_account(db, first_visit_sale, days_ago=10):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL)
    account = Account(
        name="New Store", account_type=AccountType.BAR, city="Plant City",
        latitude=HOME_BASE_LAT, longitude=HOME_BASE_LON, rep=rep,
    )
    db.add_all([rep, account, Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=days_ago),
                                    sale_amount=first_visit_sale)])
    db.commit()
    return account, rep


@pytest.mark.parametrize(("first_sale", "interval", "frequency"), [(120.0, 14, "Bi-Weekly"), (0.0, 30, "Monthly")])
def test_a_new_account_is_tbd_and_visited_by_whether_it_ordered_on_the_first_visit(
    db_session, first_sale, interval, frequency
):
    account, _ = _new_account(db_session, first_sale)

    grade = grade_all_accounts(db_session, TODAY)[account.id]

    assert (grade.grade, grade.action, grade.interval_days, grade.service_frequency) == (
        "TBD", "New account", interval, frequency,
    )
    assert ("Ordered" if first_sale else "No order") in grade.reason


def test_a_later_order_does_not_change_the_new_accounts_first_visit_tier(db_session):
    account, rep = _new_account(db_session, 0.0, days_ago=20)
    db_session.add(Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=5), sale_amount=500.0))
    db_session.commit()

    assert grade_all_accounts(db_session, TODAY)[account.id].interval_days == 30


def test_a_new_account_is_graded_from_its_sixtieth_day(db_session):
    account, _ = _new_account(db_session, 2000.0, days_ago=59)
    assert grade_all_accounts(db_session, TODAY)[account.id].grade == "TBD"

    later = grade_all_accounts(db_session, TODAY + timedelta(days=1))[account.id]

    # $2,000 over its 60 days -- not spread over the 5-month window.
    assert later.grade == "A"
    assert later.monthly_sales == round(2000 / (60 / 30.44), 2)
    assert "its 60 days since the first visit" in later.reason


def test_new_returning_and_established_accounts_are_measured_over_90_150_and_150_days(db_session):
    # AC-2.1.3 / TC-2.1.3: a new account first visited 90 days ago is measured
    # over its 90 days, its first-visit sale included; a returning 30-day
    # account and an established 300-day account use the full 150 days.
    new, rep = _new_account(db_session, 900.0, days_ago=90)
    returning, _ = _new_account(db_session, 900.0, days_ago=30)
    db_session.add(MonthlySales(account=returning, customer_name="New Store", year=TODAY.year - 1, month=3, amount=900.0))
    established, _ = _new_account(db_session, 900.0, days_ago=300)
    db_session.add(Visit(account=established, rep=rep, visit_date=TODAY - timedelta(days=10), sale_amount=900.0))
    db_session.commit()

    grades = grade_all_accounts(db_session, TODAY)

    assert grades[new.id].monthly_sales == round(900 / (90 / 30.44), 2)
    assert "its 90 days since the first visit" in grades[new.id].reason
    for account in (returning, established):
        assert grades[account.id].monthly_sales == round(900 / MONTHS_IN_WINDOW, 2)
        assert "over the last 5 months" in grades[account.id].reason


def test_a_returning_customer_is_graded_normally_not_tbd(db_session):
    # Its first visit in the (2026-only) Mobisoft export is recent, but it
    # bought last year -- not a new account, so it gets a real grade over
    # the full window, with last year shown for context.
    account, _ = _new_account(db_session, 0.0)
    db_session.add(MonthlySales(account=account, customer_name="New Store", year=TODAY.year - 1, month=3, amount=900.0))
    db_session.commit()

    grade = grade_all_accounts(db_session, TODAY)[account.id]

    assert grade.grade in GRADE_ORDER
    assert "over the last 5 months" in grade.reason
    assert "$900 last year" in grade.reason


def test_a_managers_pinned_grade_wins_over_tbd(db_session):
    account, _ = _new_account(db_session, 0.0)
    account.override_grade = "B"
    db_session.commit()

    assert grade_all_accounts(db_session, TODAY)[account.id].grade == "B"


@pytest.mark.parametrize(("pinned", "band"), [("A", "A is $400+/month"), ("D", "D is under $60/month")])
def test_a_pinned_grades_reason_states_monthly_sales_and_its_band(db_session, pinned, band):
    """AC-6.1.3: a pinned grade's reason still states the account's average
    monthly sales and the band of the grade it shows."""
    account = _account(db_session, monthly_sales=120)
    account.override_grade = pinned
    db_session.commit()

    reason = grade_all_accounts(db_session, TODAY)[account.id].reason

    assert reason.startswith(f"Grade {pinned}: pinned by a manager, overriding the computed grade")
    assert "$120/month over the last 5 months" in reason
    assert band in reason


def test_a_new_account_that_ordered_is_routed_every_two_weeks(db_session):
    _new_account(db_session, 150.0, days_ago=14)

    stop = generate_routes(db_session, as_of=TODAY)["Test Rep"]["stops"][0]

    assert (stop["grade"], stop["effective_interval_days"]) == ("TBD", 14)


def test_the_policy_file_holds_the_rules():
    from app.services.grading import GradingPolicy

    policy = GradingPolicy.load()
    assert (policy.window_days, policy.thresholds, policy.new_account_days) == (
        150, (("A", 400.0), ("B", 240.0), ("C", 60.0)), 60,
    )
    assert (policy.new_interval_ordered, policy.new_interval_no_order, policy.drop_last_year_sales) == (14, 30, 500.0)


def test_the_route_sheet_grade_does_not_decide_the_grade(db_session):
    """The sponsor's sheet is a dated snapshot (AGENTS D24) -- grades come from visits."""
    account = _account(db_session, monthly_sales=20)
    account.route_snapshot = RouteSnapshot(source_file="sheet.csv", source_grade="A", source_service_frequency="Weekly")
    db_session.commit()

    assert grade_all_accounts(db_session, TODAY)[account.id].grade == "D"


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
