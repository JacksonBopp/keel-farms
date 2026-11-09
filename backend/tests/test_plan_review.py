"""How a planned week went (plan_review), and carrying skipped stops into
the next week (manager_control.serialize_plan's newly_due)."""

from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.base import Base
from app.db.models import (
    Account,
    AccountType,
    PlanStatus,
    Rep,
    RepRole,
    RoutePlan,
    RoutePlanStop,
    Visit,
)
from app.services import manager_control
from app.services.plan_review import review_plan, skipped_accounts

pytestmark = pytest.mark.usefixtures("grade_on_as_of")

LAST_WEEK = date(2026, 8, 24)  # a Monday
THIS_WEEK = LAST_WEEK + timedelta(weeks=1)


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture()
def reps(db):
    dana = Rep(name="Dana", role=RepRole.ROUTE_PEDAL)
    eli = Rep(name="Eli", role=RepRole.SALES_UPSELL)
    db.add_all([dana, eli])
    db.flush()
    return dana, eli


def _account(db, rep, name):
    account = Account(
        name=name, account_type=AccountType.BAR, city="Plant City", latitude=HOME_BASE_LAT + 0.01,
        longitude=HOME_BASE_LON, rep=rep,
    )
    db.add(account)
    db.flush()
    return account


def _plan(db, week_start, stops, status=PlanStatus.APPROVED):
    """stops: (rep, account, day offset in the week) in driving order."""
    now = datetime(2026, 8, 20, 9, tzinfo=timezone.utc)
    plan = RoutePlan(week_start=week_start, as_of=week_start, status=status, created_at=now, updated_at=now)
    plan.stops = [
        RoutePlanStop(rep=rep, account=account, stop_order=i, day_date=week_start + timedelta(days=offset))
        for i, (rep, account, offset) in enumerate(stops, start=1)
    ]
    db.add(plan)
    db.commit()
    return plan


def _visit(db, rep, account, day, sale=150.0):
    db.add(Visit(account=account, rep=rep, visit_date=day, sale_amount=sale))
    db.commit()


def test_counts_planned_stops_visited_and_not_off_plan_visits_and_sales_per_rep(db, reps):
    dana, eli = reps
    a, b, c, d = (_account(db, dana, n) for n in ("Alpha", "Bravo", "Charlie", "Delta"))
    e = _account(db, eli, "Echo")
    plan = _plan(db, LAST_WEEK, [(dana, a, 0), (dana, b, 0), (dana, c, 1), (eli, e, 2)])
    _visit(db, dana, a, LAST_WEEK, sale=200)
    _visit(db, dana, c, LAST_WEEK + timedelta(days=2), sale=0)  # a day late still counts
    _visit(db, dana, d, LAST_WEEK + timedelta(days=3), sale=90)  # not on the plan
    _visit(db, eli, e, LAST_WEEK + timedelta(days=6), sale=300)  # Sunday ends the week
    _visit(db, dana, b, THIS_WEEK, sale=500)  # next week: not this plan's

    review = review_plan(db, plan)

    assert review["coverage"] == "complete"
    assert review["data_through"] == THIS_WEEK.isoformat()
    by_rep = {r["rep_name"]: r for r in review["by_rep"]}
    assert by_rep["Dana"] == {
        "rep_name": "Dana", "planned": 3, "visited": 2, "not_visited": 1, "completion": 0.667,
        "off_plan_visits": 1, "off_plan_accounts": ["Delta"], "visits_logged": 3, "zero_sale_visits": 1,
        "sales_logged": 290.0,
    }
    assert by_rep["Eli"]["completion"] == 1.0
    assert review["overall"] == {
        "planned": 4, "visited": 3, "completion": 0.75, "off_plan_visits": 1, "sales_logged": 590.0,
    }
    assert [(s["account_name"], s["rep_name"], s["day_label"]) for s in review["not_visited"]] == [
        ("Bravo", "Dana", "Mon Aug 24"),
    ]


def test_says_how_far_the_data_reaches_before_calling_anything_skipped(db, reps):
    dana, _ = reps
    a, b = _account(db, dana, "Alpha"), _account(db, dana, "Bravo")
    plan = _plan(db, LAST_WEEK, [(dana, a, 0), (dana, b, 4)])

    assert review_plan(db, plan)["coverage"] == "none"
    assert skipped_accounts(db, plan) == set()

    _visit(db, dana, a, LAST_WEEK + timedelta(days=1))  # the export ends on Tuesday
    review = review_plan(db, plan)
    assert (review["coverage"], review["data_through"]) == ("partial", "2026-08-25")
    assert skipped_accounts(db, plan) == set()  # Bravo is Friday's: not skipped yet

    _visit(db, dana, a, LAST_WEEK + timedelta(days=7))  # data now reaches past Sunday
    assert review_plan(db, plan)["coverage"] == "complete"
    assert skipped_accounts(db, plan) == {b.id}


def test_lists_stops_not_visited_by_rep_in_the_order_the_days_were_driven(db, reps):
    dana, eli = reps
    friday, monday, tuesday = _account(db, dana, "A Friday"), _account(db, dana, "B Monday"), _account(db, dana, "C Tuesday")
    echo = _account(db, eli, "Echo")
    # "Fri Aug 28" sorts before "Mon Aug 24" as text; the list must follow the dates.
    plan = _plan(db, LAST_WEEK, [(eli, echo, 0), (dana, friday, 4), (dana, monday, 0), (dana, tuesday, 1)])

    review = review_plan(db, plan)

    assert [(s["rep_name"], s["day_label"]) for s in review["not_visited"]] == [
        ("Dana", "Mon Aug 24"),
        ("Dana", "Tue Aug 25"),
        ("Dana", "Fri Aug 28"),
        ("Eli", "Mon Aug 24"),
    ]


def test_removed_stops_are_not_part_of_the_plan(db, reps):
    dana, _ = reps
    a, b = _account(db, dana, "Alpha"), _account(db, dana, "Bravo")
    plan = _plan(db, LAST_WEEK, [(dana, a, 0), (dana, b, 0)])
    plan.stops[1].removed = True  # Bravo
    db.commit()
    _visit(db, dana, a, LAST_WEEK)
    _visit(db, dana, a, LAST_WEEK + timedelta(days=7))  # the data covers the week

    review = review_plan(db, plan)
    assert review["overall"]["planned"] == 1
    assert review["not_visited"] == []
    assert skipped_accounts(db, plan) == set()


def test_a_week_with_nothing_planned_has_no_completion_rate(db, reps):
    plan = _plan(db, LAST_WEEK, [])
    assert review_plan(db, plan)["overall"]["completion"] is None


def test_a_stop_skipped_last_week_leads_the_accounts_come_due_this_week(db, reps):
    """Carried over: an account planned last week but not visited is due
    again, and is flagged and listed first among accounts not yet in this week's plan."""
    dana, _ = reps
    skipped = _account(db, dana, "Zulu Skipped")
    due = _account(db, dana, "Alpha Due")
    visited = _account(db, dana, "Visited")
    for account in (skipped, due, visited):
        _visit(db, dana, account, LAST_WEEK - timedelta(days=40))  # long overdue
    _plan(db, LAST_WEEK, [(dana, skipped, 0), (dana, visited, 1)])
    _visit(db, dana, visited, LAST_WEEK + timedelta(days=1))
    _visit(db, dana, visited, THIS_WEEK)  # the data covers all of last week
    this_week = _plan(db, THIS_WEEK, [], status=PlanStatus.DRAFT)

    with (
        patch.object(manager_control, "_today", return_value=THIS_WEEK + timedelta(days=1)),
        patch("app.services.routing.is_osrm_available", return_value=False),
        patch("app.services.manager_control.is_osrm_available", return_value=False),
    ):
        newly_due = manager_control.serialize_plan(db, this_week)["newly_due"]

    assert [(d["account_name"], d["skipped_last_week"]) for d in newly_due][:2] == [
        ("Zulu Skipped", True),
        ("Alpha Due", False),
    ]
    assert all(not d["skipped_last_week"] for d in newly_due[1:])
