"""SRS S-5.1-5.4: the dashboard's zero-sale rate, revenue per stop and new
PODs for a selected period. Each account row carries exact counts for the
period, so the dashboard's figures are sums over the accounts shown -- the
filtered ones -- never an average of averages."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base, get_db
from app.db.models import Account, AccountType, Rep, RepRole, Visit
from app.main import app
from app.services.recommendation import period_bounds, recommend_daily_assignments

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


def _account(db, name, visits):
    """visits: (days before TODAY, sale amount, new POD?)"""
    rep = db.query(Rep).first() or Rep(name="Rep One", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    account = Account(name=name, account_type=AccountType.BAR, city="Dover", rep=rep)
    db.add(account)
    for days, amount, pod in visits:
        db.add(Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=days), sale_amount=amount, is_new_pod=pod))
    db.commit()
    return account


def _totals(rows):
    stops = sum(r["visits_in_window"] for r in rows)
    return {
        "stops": stops,
        "zero_sale_rate": sum(r["zero_sale_stops"] for r in rows) / stops,
        "revenue_per_stop": sum(r["total_sales"] for r in rows) / stops,
        "new_pods": sum(r["new_pod_visits"] for r in rows),
    }


def test_one_zero_sale_stop_out_of_four_is_a_25_percent_rate(db):
    """TC-5.1.1."""
    _account(db, "Store", [(1, 100.0, False), (2, 0.0, False), (3, 50.0, False), (4, 80.0, False)])

    totals = _totals(recommend_daily_assignments(db, as_of=TODAY))

    assert (totals["stops"], totals["zero_sale_rate"]) == (4, 0.25)


def test_revenue_per_stop_is_total_sales_over_stops_not_an_average_of_averages(db):
    """TC-5.2.1: $1,000 over 10 stops is $100 a stop."""
    _account(db, "One big stop", [(1, 400.0, False)])
    _account(db, "Nine small stops", [(d, 600.0 / 9, False) for d in range(2, 11)])

    rows = recommend_daily_assignments(db, as_of=TODAY)

    assert _totals(rows)["revenue_per_stop"] == pytest.approx(100.0)
    # What the dashboard used to show: (400 + 66.67) / 2.
    assert sum(r["avg_sale_per_stop"] for r in rows) / len(rows) == pytest.approx(233.33, abs=0.01)


def test_a_chosen_week_counts_only_its_own_new_pod_visits(db):
    """TC-5.3.1: a week with 4 new-POD visits shows 4."""
    week_start = TODAY - timedelta(days=20)
    in_week = [(20 - d, 50.0, True) for d in range(4)] + [(15, 50.0, False)]
    outside = [(25, 50.0, True), (3, 50.0, True)]
    _account(db, "Store", in_week + outside)

    rows = recommend_daily_assignments(db, as_of=TODAY, start=week_start, end=week_start + timedelta(days=6))

    assert _totals(rows)["new_pods"] == 4
    assert _totals(rows)["stops"] == 5


def test_an_account_with_no_visits_in_the_period_is_left_out_but_keeps_its_real_last_visit(db):
    _account(db, "Quiet lately", [(40, 100.0, False), (5, 30.0, False)])

    (row,) = recommend_daily_assignments(db, as_of=TODAY, start=TODAY - timedelta(days=45), end=TODAY - timedelta(days=30))
    assert recommend_daily_assignments(db, as_of=TODAY, start=TODAY - timedelta(days=60), end=TODAY - timedelta(days=50)) == []

    assert row["visits_in_window"] == 1
    # Its last visit is the real one, after the period -- the same one route planning uses.
    assert row["last_visit_date"] == (TODAY - timedelta(days=5)).isoformat()


def test_the_period_defaults_to_the_last_days_of_data_and_must_run_forwards(db):
    _account(db, "Store", [(10, 50.0, False)])
    data_end = TODAY - timedelta(days=10)

    assert period_bounds(db, TODAY, 30) == (data_end - timedelta(days=30), data_end, data_end)
    assert period_bounds(db, TODAY, 30, end=date(2026, 9, 1)) == (date(2026, 8, 2), date(2026, 9, 1), data_end)
    with pytest.raises(ValueError):
        period_bounds(db, TODAY, 30, start=date(2026, 9, 10), end=date(2026, 9, 1))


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


def test_the_endpoints_take_a_custom_period(client, db):
    _account(db, "Store", [(10, 50.0, True), (40, 70.0, False)])
    start, end = (TODAY - timedelta(days=15)).isoformat(), (TODAY - timedelta(days=5)).isoformat()

    rows = client.get("/api/recommendations/accounts", params={"start": start, "end": end}).json()
    assert [(r["visits_in_window"], r["total_sales"], r["new_pod_visits"]) for r in rows] == [(1, 50.0, 1)]
    assert client.get("/api/recommendations/period", params={"start": start, "end": end}).json() == {
        "start": start,
        "end": end,
        "data_through": (TODAY - timedelta(days=10)).isoformat(),
    }
    backwards = {"start": end, "end": start}
    assert client.get("/api/recommendations/accounts", params=backwards).status_code == 422
    assert client.get("/api/recommendations/period", params=backwards).status_code == 422
    assert client.get("/api/policy").json()["zero_sale_baseline_rate"] == 0.55
