from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.base import Base
from app.db.models import Account, AccountType, Rep, RepRole, Visit
from app.services.activation import (
    GRID_CELL_MILES,
    MIN_ACCOUNTS_PER_CLUSTER,
    suggest_activation_candidates,
)

TODAY = date(2026, 9, 3)


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _make_account(db, rep, name, lat, lon, city="Plant City"):
    account = Account(
        name=name,
        account_type=AccountType.LIQUOR_STORE,
        city=city,
        latitude=lat,
        longitude=lon,
        rep=rep,
    )
    db.add(account)
    db.flush()
    return account


def _add_visits(db, account, rep, sale_amount, count=3):
    for weeks_ago in range(1, count + 1):
        db.add(
            Visit(
                account=account,
                rep=rep,
                visit_date=TODAY - timedelta(weeks=weeks_ago),
                sale_amount=sale_amount,
                dwell_minutes=15,
            )
        )
    db.commit()


def test_no_candidates_below_the_minimum_cluster_size(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()

    # Only 2 accounts at the same point -- below MIN_ACCOUNTS_PER_CLUSTER.
    assert MIN_ACCOUNTS_PER_CLUSTER > 2
    for i in range(2):
        account = _make_account(db_session, rep, f"Account {i}", HOME_BASE_LAT, HOME_BASE_LON)
        _add_visits(db_session, account, rep, 150.0)

    results = suggest_activation_candidates(db_session, as_of=TODAY)

    assert results == []


def test_forms_a_candidate_from_a_dense_cluster(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()

    # 3 accounts essentially at the same point, all performing well.
    for i in range(3):
        account = _make_account(
            db_session, rep, f"Account {i}", HOME_BASE_LAT + i * 0.001, HOME_BASE_LON, city="Plant City"
        )
        _add_visits(db_session, account, rep, 200.0)

    results = suggest_activation_candidates(db_session, as_of=TODAY)

    assert len(results) == 1
    candidate = results[0]
    assert candidate["account_count"] == 3
    assert candidate["avg_sale_per_stop"] == 200.0
    assert candidate["area_label"] == "Near Plant City"
    assert "Plant City" in candidate["reason"] or "3 active accounts" in candidate["reason"]


def test_accounts_far_apart_form_separate_clusters(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()

    # 3 accounts clustered near home base...
    for i in range(3):
        account = _make_account(db_session, rep, f"Near {i}", HOME_BASE_LAT + i * 0.001, HOME_BASE_LON)
        _add_visits(db_session, account, rep, 150.0)

    # ...and 3 accounts clustered ~30 miles away (well beyond one grid cell).
    far_lat = HOME_BASE_LAT + (30 / 69.0)
    for i in range(3):
        account = _make_account(db_session, rep, f"Far {i}", far_lat + i * 0.001, HOME_BASE_LON, city="Lakeland")
        _add_visits(db_session, account, rep, 150.0)

    results = suggest_activation_candidates(db_session, as_of=TODAY)

    assert len(results) == 2
    account_counts = sorted(c["account_count"] for c in results)
    assert account_counts == [3, 3]


def test_ranks_by_density_times_performance(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()

    # Weaker cluster: 3 accounts at $100/stop (score 300).
    for i in range(3):
        account = _make_account(db_session, rep, f"Weak {i}", HOME_BASE_LAT + i * 0.001, HOME_BASE_LON)
        _add_visits(db_session, account, rep, 100.0)

    # Stronger cluster: 3 accounts at $300/stop (score 900), far enough
    # away to land in a different grid cell.
    far_lat = HOME_BASE_LAT + (30 / 69.0)
    for i in range(3):
        account = _make_account(db_session, rep, f"Strong {i}", far_lat + i * 0.001, HOME_BASE_LON)
        _add_visits(db_session, account, rep, 300.0)

    results = suggest_activation_candidates(db_session, as_of=TODAY)

    assert results[0]["avg_sale_per_stop"] == 300.0
    assert results[1]["avg_sale_per_stop"] == 100.0


def test_counts_accounts_flagged_for_increased_frequency(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()

    # 2 high performers (>= $150/stop, "increase_frequency") + 1 "maintain".
    for i in range(2):
        account = _make_account(db_session, rep, f"High {i}", HOME_BASE_LAT + i * 0.001, HOME_BASE_LON)
        _add_visits(db_session, account, rep, 200.0)
    maintain_account = _make_account(db_session, rep, "Maintain", HOME_BASE_LAT + 0.002, HOME_BASE_LON)
    _add_visits(db_session, maintain_account, rep, 130.0)

    results = suggest_activation_candidates(db_session, as_of=TODAY)

    assert len(results) == 1
    assert results[0]["accounts_flagged_increase_frequency"] == 2


def test_returns_empty_list_with_no_accounts(db_session):
    assert suggest_activation_candidates(db_session, as_of=TODAY) == []


def test_grid_cell_size_is_reasonable_for_a_single_activation_location():
    # Sanity check on the constant itself, not the algorithm -- a multi-
    # county grid cell would defeat the point of "one location."
    assert 1 <= GRID_CELL_MILES <= 15
