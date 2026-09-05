from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.base import Base
from app.db.models import Account, AccountType, Rep, RepRole, Visit
from app.services.distance import haversine_miles
from app.services.routing import generate_routes

TODAY = date(2026, 9, 3)


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _make_account(db, rep, name, lat, lon):
    account = Account(
        name=name,
        account_type=AccountType.LIQUOR_STORE,
        city="Plant City",
        latitude=lat,
        longitude=lon,
        rep=rep,
    )
    db.add(account)
    db.flush()
    return account


def _add_visits(db, account, rep, days_ago_list, sale_amount):
    for days_ago in days_ago_list:
        db.add(
            Visit(
                account=account,
                rep=rep,
                visit_date=TODAY - timedelta(days=days_ago),
                sale_amount=sale_amount,
                dwell_minutes=20,
            )
        )
    db.commit()


def test_haversine_zero_distance_for_same_point():
    assert haversine_miles(28.0, -82.0, 28.0, -82.0) == 0


def test_never_visited_account_is_always_due(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    _make_account(db_session, rep, "New Account", HOME_BASE_LAT, HOME_BASE_LON)
    db_session.commit()

    routes = generate_routes(db_session, as_of=TODAY)

    stops = routes["Test Rep"]
    assert len(stops) == 1
    assert stops[0]["days_since_last_visit"] is None
    assert "Never visited" in stops[0]["reason"]


def test_recently_visited_maintain_account_is_not_due(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    account = _make_account(db_session, rep, "Recently Visited", HOME_BASE_LAT, HOME_BASE_LON)
    # 3 visits at $130 (avg -> "maintain" category, 14-day interval), most
    # recent only 5 days ago -- should NOT be due yet.
    _add_visits(db_session, account, rep, [5, 12, 19], 130.0)

    routes = generate_routes(db_session, as_of=TODAY)

    assert routes == {}


def test_stale_maintain_account_is_due(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    account = _make_account(db_session, rep, "Stale Account", HOME_BASE_LAT, HOME_BASE_LON)
    # Same "maintain" category, but most recent visit was 20 days ago,
    # past the 14-day interval -- should be due.
    _add_visits(db_session, account, rep, [20, 27, 34], 130.0)

    routes = generate_routes(db_session, as_of=TODAY)

    assert len(routes["Test Rep"]) == 1
    assert routes["Test Rep"][0]["days_since_last_visit"] == 20


def test_orders_stops_nearest_neighbor_from_home_base(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()

    # ~1 mile north vs. ~10 miles north of home base -- the closer one
    # should be visited first.
    _make_account(db_session, rep, "Far Account", HOME_BASE_LAT + 0.15, HOME_BASE_LON)
    _make_account(db_session, rep, "Near Account", HOME_BASE_LAT + 0.015, HOME_BASE_LON)
    db_session.commit()

    routes = generate_routes(db_session, as_of=TODAY)

    stops = routes["Test Rep"]
    assert [s["account_name"] for s in stops] == ["Near Account", "Far Account"]
    assert stops[0]["stop_order"] == 1
    assert stops[1]["stop_order"] == 2


def test_rejects_non_positive_planning_days(db_session):
    with pytest.raises(ValueError):
        generate_routes(db_session, planning_days=0)
