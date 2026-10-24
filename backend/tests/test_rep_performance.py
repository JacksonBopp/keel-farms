from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import Account, AccountType, Rep, RepRole, Visit
from app.services.rep_performance import rep_performance

TODAY = date(2026, 9, 3)


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _make_account(db, rep, name):
    account = Account(
        name=name,
        account_type=AccountType.LIQUOR_STORE,
        city="Plant City",
        latitude=28.0,
        longitude=-82.1,
        rep=rep,
    )
    db.add(account)
    db.flush()
    return account


def test_aggregates_visits_across_multiple_accounts_for_one_rep(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    account_a = _make_account(db_session, rep, "Account A")
    account_b = _make_account(db_session, rep, "Account B")

    db_session.add_all(
        [
            Visit(account=account_a, rep=rep, visit_date=TODAY - timedelta(days=5), sale_amount=100.0, dwell_minutes=10),
            Visit(account=account_b, rep=rep, visit_date=TODAY - timedelta(days=6), sale_amount=200.0, dwell_minutes=30),
        ]
    )
    db_session.commit()

    results = rep_performance(db_session, as_of=TODAY)

    assert len(results) == 1
    assert results[0]["rep_name"] == "Test Rep"
    assert results[0]["visits_in_window"] == 2
    assert results[0]["accounts_visited"] == 2
    assert results[0]["avg_sale_per_stop"] == 150.0
    assert results[0]["avg_dwell_minutes"] == 20.0
    assert results[0]["total_revenue"] == 300.0
    assert results[0]["zero_sale_rate"] == 0.0


def test_counts_accounts_visited_not_visits_for_repeat_stops(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    account = _make_account(db_session, rep, "Repeat Account")

    db_session.add_all(
        [
            Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=5), sale_amount=100.0, dwell_minutes=10),
            Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=12), sale_amount=100.0, dwell_minutes=10),
        ]
    )
    db_session.commit()

    results = rep_performance(db_session, as_of=TODAY)

    assert results[0]["visits_in_window"] == 2
    assert results[0]["accounts_visited"] == 1


def test_rep_with_no_visits_in_window_has_null_averages(db_session):
    rep = Rep(name="Idle Rep", role=RepRole.SALES_UPSELL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    account = _make_account(db_session, rep, "Old Account")
    db_session.add(
        Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=200), sale_amount=100.0, dwell_minutes=10)
    )
    db_session.commit()

    results = rep_performance(db_session, as_of=TODAY)

    assert results[0]["visits_in_window"] == 0
    assert results[0]["accounts_visited"] == 0
    assert results[0]["avg_sale_per_stop"] is None
    assert results[0]["zero_sale_rate"] is None
    assert results[0]["avg_dwell_minutes"] is None
    assert results[0]["total_revenue"] == 0.0


def test_sorts_by_avg_sale_per_stop_with_idle_reps_last(db_session):
    top_rep = Rep(name="Top Rep", role=RepRole.SALES_UPSELL, hire_date=date(2020, 1, 1))
    idle_rep = Rep(name="Idle Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    low_rep = Rep(name="Low Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add_all([top_rep, idle_rep, low_rep])
    db_session.flush()

    top_account = _make_account(db_session, top_rep, "Top Account")
    low_account = _make_account(db_session, low_rep, "Low Account")
    db_session.add_all(
        [
            Visit(account=top_account, rep=top_rep, visit_date=TODAY - timedelta(days=5), sale_amount=300.0, dwell_minutes=10),
            Visit(account=low_account, rep=low_rep, visit_date=TODAY - timedelta(days=5), sale_amount=50.0, dwell_minutes=10),
        ]
    )
    db_session.commit()

    results = rep_performance(db_session, as_of=TODAY)

    assert [r["rep_name"] for r in results] == ["Top Rep", "Low Rep", "Idle Rep"]


def test_lookback_days_narrows_the_window(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    account = _make_account(db_session, rep, "Mixed History Account")
    db_session.add_all(
        [
            Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=5), sale_amount=200.0, dwell_minutes=30),
            Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=60), sale_amount=0.0, dwell_minutes=10),
        ]
    )
    db_session.commit()

    wide = rep_performance(db_session, as_of=TODAY, lookback_days=90)
    narrow = rep_performance(db_session, as_of=TODAY, lookback_days=30)

    assert wide[0]["visits_in_window"] == 2
    assert narrow[0]["visits_in_window"] == 1
    assert narrow[0]["avg_sale_per_stop"] == 200.0


def test_rejects_non_positive_lookback_days(db_session):
    with pytest.raises(ValueError):
        rep_performance(db_session, lookback_days=0)


def test_counts_new_pods_in_the_window(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    account = _make_account(db_session, rep, "POD Account")

    db_session.add_all(
        [
            Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=5), sale_amount=100.0, dwell_minutes=10, is_new_pod=True),
            Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=6), sale_amount=100.0, dwell_minutes=10, is_new_pod=False),
            # Outside the lookback window -- shouldn't count.
            Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=200), sale_amount=100.0, dwell_minutes=10, is_new_pod=True),
        ]
    )
    db_session.commit()

    results = rep_performance(db_session, as_of=TODAY)

    assert results[0]["new_pods_count"] == 1


def test_new_pods_count_is_zero_for_idle_rep(db_session):
    rep = Rep(name="Idle Rep", role=RepRole.SALES_UPSELL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    account = _make_account(db_session, rep, "Old Account")
    db_session.add(
        Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=200), sale_amount=100.0, dwell_minutes=10)
    )
    db_session.commit()

    results = rep_performance(db_session, as_of=TODAY)

    assert results[0]["new_pods_count"] == 0


def test_a_rep_whose_role_is_not_known_yet_is_listed_with_no_role(db_session):
    db_session.add(Rep(name="Agent 0009", role=None))
    db_session.commit()

    (result,) = rep_performance(db_session, as_of=TODAY)

    assert result["role"] is None
