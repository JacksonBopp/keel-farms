"""SRS S-2.4: every account whose days since its last visit exceed its
cadence interval is flagged with the days overdue; On-Demand (D) accounts
never are."""

from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base, get_db
from app.db.models import Account, AccountType, Rep, RepRole, Visit
from app.main import app
from app.services.overdue import overdue_accounts
from app.services.recommendation import recommend_daily_assignments
from app.services.routing import due_stops_by_account

TODAY = date(2026, 9, 30)


@pytest.fixture()
def engine():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return engine


@pytest.fixture()
def db(engine):
    session = sessionmaker(bind=engine, autoflush=False)()
    yield session
    session.close()


def _account(db, name, grade=None, last_visit_days_ago=None, interval=None, today=TODAY):
    rep = db.query(Rep).first() or Rep(name="Rep One", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    account = Account(
        name=name,
        account_type=AccountType.BAR,
        city="Dover",
        latitude=28.0,
        longitude=-82.2,
        rep=rep,
        override_grade=grade,
        override_interval_days=interval,
    )
    db.add(account)
    if last_visit_days_ago is not None:
        # An older first visit too, so the account is past its first 60 days.
        for days in (last_visit_days_ago, 200):
            db.add(Visit(account=account, rep=rep, visit_date=today - timedelta(days=days), sale_amount=50.0))
    db.commit()
    return account


def _rows(db, as_of=TODAY):
    return {r["account_name"]: r for r in recommend_daily_assignments(db, as_of=as_of)}


@pytest.mark.usefixtures("grade_on_as_of")
def test_a_weekly_account_ten_days_on_is_three_days_overdue_and_a_monthly_one_at_twenty_is_not(db):
    """TC-2.4.1 / AC-2.4.1."""
    _account(db, "Weekly", grade="A", last_visit_days_ago=10)
    _account(db, "Monthly", grade="C", last_visit_days_ago=20)

    rows = _rows(db)
    listed = overdue_accounts(db, TODAY)

    assert (rows["Weekly"]["days_overdue"], rows["Monthly"]["days_overdue"]) == (3, 0)
    assert rows["Weekly"]["last_visit_date"] == (TODAY - timedelta(days=10)).isoformat()
    assert [(e["account_name"], e["days_overdue"], e["interval_days"]) for e in listed["overdue"]] == [("Weekly", 3, 7)]


@pytest.mark.usefixtures("grade_on_as_of")
def test_an_on_demand_account_is_never_overdue(db):
    _account(db, "On demand", grade="D", last_visit_days_ago=80)

    assert _rows(db)["On demand"]["days_overdue"] is None
    assert overdue_accounts(db, TODAY)["overdue"] == []


@pytest.mark.usefixtures("grade_on_as_of")
def test_a_pinned_interval_sets_when_it_is_overdue(db):
    _account(db, "Pinned", grade="C", last_visit_days_ago=20, interval=14)

    assert _rows(db)["Pinned"]["days_overdue"] == 6
    assert [e["days_overdue"] for e in overdue_accounts(db, TODAY)["overdue"]] == [6]


@pytest.mark.usefixtures("grade_on_as_of")
def test_an_account_unvisited_for_months_is_listed_even_though_the_dashboard_table_leaves_it_out(db):
    _account(db, "Forgotten", grade="B", last_visit_days_ago=120)
    _account(db, "Recent", grade="A", last_visit_days_ago=9)

    assert "Forgotten" not in _rows(db)  # no visits in the 90-day window
    overdue = overdue_accounts(db, TODAY)["overdue"]

    # Most overdue first.
    assert [(e["account_name"], e["days_overdue"], e["grade"]) for e in overdue] == [("Forgotten", 106, "B"), ("Recent", 2, "A")]


@pytest.mark.usefixtures("grade_on_as_of")
def test_a_never_visited_account_is_listed_apart_as_not_visited_yet(db):
    _account(db, "Brand new")
    _account(db, "Weekly", grade="A", last_visit_days_ago=10)

    listed = overdue_accounts(db, TODAY)

    assert [e["account_name"] for e in listed["not_visited"]] == ["Brand new"]
    assert [e["account_name"] for e in listed["overdue"]] == ["Weekly"]


@pytest.mark.usefixtures("grade_on_as_of")
def test_the_dashboard_and_route_planning_agree_on_every_due_date(db):
    for i, (grade, days) in enumerate([("A", 3), ("A", 12), ("B", 15), ("C", 29), ("C", 45), ("D", 10)]):
        _account(db, f"Account {i}", grade=grade, last_visit_days_ago=days)

    recs = recommend_daily_assignments(db, as_of=TODAY)
    due = due_stops_by_account(db, TODAY, recommendations=recs)

    for row in recs:
        planned = due.get(row["account_id"])
        assert row["next_visit_due"] == (planned["due_date"].isoformat() if planned else None)


@pytest.mark.usefixtures("grade_on_as_of")
def test_it_says_when_visits_were_last_imported_and_whether_that_is_old(db):
    _account(db, "Weekly", grade="A", last_visit_days_ago=10)

    stale = overdue_accounts(db, TODAY)
    fresh = overdue_accounts(db, TODAY - timedelta(days=5))

    assert (stale["visits_imported_through"], stale["import_age_days"], stale["stale_import"]) == (
        (TODAY - timedelta(days=10)).isoformat(),
        10,
        True,
    )
    assert (fresh["import_age_days"], fresh["stale_import"]) == (5, False)


@pytest.fixture()
def client(engine):
    sessions = sessionmaker(bind=engine)

    def override_get_db():
        session = sessions()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_the_overdue_endpoint(client, db):
    today = datetime.now(tz=timezone.utc).date()  # the endpoint measures against today
    _account(db, "Weekly", grade="A", last_visit_days_ago=10, today=today)

    body = client.get("/api/accounts/overdue").json()

    assert set(body) == {"as_of", "visits_imported_through", "import_age_days", "stale_import", "overdue", "not_visited"}
    assert [(e["account_name"], e["days_overdue"]) for e in body["overdue"]] == [("Weekly", 3)]
