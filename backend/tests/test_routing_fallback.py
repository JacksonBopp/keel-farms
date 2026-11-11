"""SRS S-N3.1: with road routing (OSRM) unavailable a plan is still made, on
straight-line distances, and the plan says so -- both how the miles shown
were measured and how its stop order was worked out."""

import itertools
from contextlib import contextmanager
from datetime import date
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.base import Base
from app.db.models import Account, AccountType, Rep, RepRole
from app.services import manager_control
from app.services.distance import haversine_miles
from app.services.manager_control import open_week, reoptimize_plan, serialize_plan, suggest_week
from app.services.routing import plan_week

MONDAY = date(2026, 8, 31)


def _batch(lat, lon, destinations, client=None):
    return [haversine_miles(lat, lon, a, b) for a, b in destinations]


def _route_with_legs(coords, client=None):
    return {"leg_miles": [haversine_miles(*a, *b) for a, b in itertools.pairwise(coords)], "geometry": coords}


@contextmanager
def _osrm(up: bool, day_routes: bool = True):
    """OSRM reachable or not; `day_routes` False = up, but no road route found."""
    with (
        patch.object(manager_control, "_today", return_value=MONDAY),
        patch("app.services.routing.is_osrm_available", return_value=up),
        patch("app.services.manager_control.is_osrm_available", return_value=up),
        patch("app.services.routing.get_travel_distances_miles_batch", side_effect=_batch),
        patch("app.services.routing.get_route_geometry", return_value=None),
        patch(
            "app.services.manager_control.get_route_with_legs",
            side_effect=_route_with_legs if day_routes else (lambda coords, client=None: None),
        ),
    ):
        yield


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False)()
    rep = Rep(name="Dana", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    session.add_all(
        Account(
            name=f"Store {i}",
            account_type=AccountType.BAR,
            city="Plant City",
            latitude=HOME_BASE_LAT + 0.02 * i,
            longitude=HOME_BASE_LON,
            rep=rep,
        )
        for i in range(1, 4)
    )
    session.commit()
    yield session
    session.close()


@pytest.mark.usefixtures("grade_on_as_of")
def test_with_road_routing_down_a_plan_is_still_made_and_marked_straight_line(db):
    """TC-N3.1.1 / AC-N3.1.1."""
    with _osrm(up=False):
        assert plan_week(db, as_of=MONDAY, planning_days=6)["road_distances"] is False
        suggestion = suggest_week(db)
        shown = serialize_plan(db, open_week(db))

    assert suggestion["distances"] == "straight_line"
    assert sum(len(stops) for stops in shown["routes"].values()) == 3
    assert (shown["distances"], shown["stop_order_distances"]) == ("straight_line", "straight_line")


@pytest.mark.usefixtures("grade_on_as_of")
def test_with_road_routing_up_the_plan_says_road(db):
    with _osrm(up=True):
        suggestion = suggest_week(db)
        shown = serialize_plan(db, open_week(db))

    assert suggestion["distances"] == "road"
    assert (shown["distances"], shown["stop_order_distances"]) == ("road", "road")


@pytest.mark.usefixtures("grade_on_as_of")
def test_a_plan_made_without_roads_keeps_saying_so_until_it_is_re_optimized(db):
    with _osrm(up=False):
        plan = open_week(db)
    with _osrm(up=True):
        shown = serialize_plan(db, plan)
        # Miles are measured by road now; the order was not.
        assert (shown["distances"], shown["stop_order_distances"]) == ("road", "straight_line")

        reoptimized = serialize_plan(db, reoptimize_plan(db, plan.id))

    assert reoptimized["stop_order_distances"] == "road"


@pytest.mark.usefixtures("grade_on_as_of")
def test_a_day_with_no_road_route_counts_as_straight_line_miles(db):
    with _osrm(up=True):
        plan = open_week(db)
    with _osrm(up=True, day_routes=False):
        shown = serialize_plan(db, plan)

    assert (shown["distances"], shown["stop_order_distances"]) == ("straight_line", "road")


@pytest.mark.usefixtures("grade_on_as_of")
def test_a_plan_saved_before_this_was_recorded_makes_no_claim_about_its_order(db):
    with _osrm(up=False):
        plan = open_week(db)
        plan.built_with_road_distances = None
        db.commit()
        shown = serialize_plan(db, plan)

    assert shown["stop_order_distances"] is None
