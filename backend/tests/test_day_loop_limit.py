"""SRS S-3.6: no day's route, from Keel Farms and back, is longer than
MAX_DAY_LOOP_MILES (160, routing_policy.json). A stop that would make it so
moves to another day, takes a lower-priority stop's place, or is listed as
Over Capacity (S-3.7)."""

import math
from datetime import date, time
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.base import Base
from app.db.models import Account, AccountType, Rep, RepRole
from app.services import manager_control
from app.services.distance import haversine_miles
from app.services.manager_control import add_stop, open_week, serialize_plan
from app.services.rep_week import WorkDay
from app.services.reps import set_standard_week
from app.services.routing import (
    MAX_DAY_LOOP_MILES,
    TOO_FAR_FOR_A_DAY,
    _fit_days,
    _straight_loop,
    plan_week,
)

MONDAY = date(2026, 8, 31)
TUESDAY = date(2026, 9, 1)
MILES_PER_DEGREE_LAT = haversine_miles(0, 0, 1, 0)
MILES_PER_DEGREE_LON = haversine_miles(HOME_BASE_LAT, 0, HOME_BASE_LAT, 1)


@pytest.fixture(autouse=True)
def _no_osrm():
    with (
        patch("app.services.routing.is_osrm_available", return_value=False),
        patch("app.services.manager_control.is_osrm_available", return_value=False),
    ):
        yield


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False)()
    yield session
    session.close()


def _point(miles: float, bearing_degrees: float) -> tuple[float, float]:
    """About `miles` from Keel Farms, 0 = north, 90 = east."""
    rad = math.radians(bearing_degrees)
    return (
        HOME_BASE_LAT + miles * math.cos(rad) / MILES_PER_DEGREE_LAT,
        HOME_BASE_LON + miles * math.sin(rad) / MILES_PER_DEGREE_LON,
    )


def _stop(name: str, miles: float, bearing: float, grade: str = "B") -> dict:
    lat, lon = _point(miles, bearing)
    return {
        "account_name": name,
        "latitude": lat,
        "longitude": lon,
        "grade": grade,
        "due_date": MONDAY,
        "reason": "Due.",
        "distance_from_previous_miles": 0.0,
    }


def _day(day: date = MONDAY) -> WorkDay:
    return WorkDay(day, time(8, 0), time(17, 0), "standard")


def _names(stops: list[dict]) -> list[str]:
    return sorted(s["account_name"] for s in stops)


def test_a_too_long_day_sends_its_far_stop_to_a_day_with_room():
    days = [(_day(), [_stop("Near", 5, 0), _stop("East", 75, 90), _stop("West", 75, 270)]), (_day(TUESDAY), [])]
    assert _straight_loop(days[0][1]) > MAX_DAY_LOOP_MILES

    unplaced = _fit_days(days, 10, use_osrm=False, client=None)

    assert unplaced == []
    for _, stops in days:
        assert _straight_loop(stops) <= MAX_DAY_LOOP_MILES
    assert len(days[1][1]) == 1 and days[1][1][0]["account_name"] in {"East", "West"}


def test_the_stop_given_up_is_the_far_one_of_the_lowest_grade():
    days = [(_day(), [_stop("A near", 5, 0, "A"), _stop("A east", 75, 90, "A"), _stop("C west", 75, 270, "C"), _stop("C near", 6, 0, "C")])]

    (listed,) = _fit_days(days, 10, use_osrm=False, client=None)

    # Not the near C stop, and never an A while a C can go.
    assert listed["account_name"] == "C west"
    assert listed["unscheduled_detail"] == TOO_FAR_FOR_A_DAY
    assert _names(days[0][1]) == ["A east", "A near", "C near"]


def test_a_higher_priority_stop_takes_a_lower_ones_place_on_a_full_day():
    days = [
        (_day(), [_stop("A west", 75, 270, "A"), _stop("B east", 75, 90, "B")]),
        (_day(TUESDAY), [_stop("C north 1", 5, 0, "C"), _stop("C north 2", 5.2, 0, "C")]),
    ]

    unplaced = _fit_days(days, 2, use_osrm=False, client=None)

    # B can't stay on Monday (300 miles) and Tuesday is full: it takes a C's
    # place there, and that C fits on Monday instead.
    assert unplaced == []
    assert "B east" in _names(days[1][1])
    assert len(days[0][1]) == len(days[1][1]) == 2
    for _, stops in days:
        assert _straight_loop(stops) <= MAX_DAY_LOOP_MILES


def test_a_lower_priority_stop_that_loses_its_place_is_listed():
    days = [
        (_day(), [_stop("A west", 75, 270, "A"), _stop("B east", 75, 90, "B")]),
        (_day(TUESDAY), [_stop("C south", 75, 180, "C")]),
    ]

    unplaced = _fit_days(days, 1, use_osrm=False, client=None)

    # One stop a day: B takes C's day, and C has nowhere to go.
    assert _names(unplaced) == ["C south"]
    assert unplaced[0]["unscheduled_reason"].value == "over_capacity"
    assert _names(days[1][1]) == ["B east"]


def test_a_day_within_the_limit_in_straight_miles_but_not_by_road_gives_up_a_stop():
    first, second = _stop("North 1", 70, 0), _stop("North 2", 70.2, 0)
    # By road: 100 miles out, then 70 back -- 170. Straight-line: 140.
    first["distance_from_previous_miles"], second["distance_from_previous_miles"] = 100.0, 0.2
    days = [(_day(), [first, second])]

    (listed,) = _fit_days(days, 10, use_osrm=False, client=None)

    assert listed["unscheduled_detail"] == "By road, Mon Aug 31 would be 170 miles, over the 160-mile daily limit."
    assert len(days[0][1]) == 1


def _rep(db):
    rep = Rep(name="Dana", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db.add(rep)
    db.commit()
    set_standard_week(db, rep.id, [0], None, None, 10)
    return rep


def _account(db, rep, name, miles, bearing):
    lat, lon = _point(miles, bearing)
    account = Account(
        name=name, account_type=AccountType.LIQUOR_STORE, city="Plant City", latitude=lat, longitude=lon, rep=rep
    )
    db.add(account)
    db.commit()
    return account


def test_no_generated_day_is_over_the_limit_with_accounts_near_the_service_edge(db_session):
    """TC-3.6.1 / AC-3.6.1."""
    rep = _rep(db_session)
    for i, bearing in enumerate((0, 60, 120, 180, 240, 300)):
        _account(db_session, rep, f"Edge {i}", 78, bearing)
    _account(db_session, rep, "Home", 3, 0)

    week = plan_week(db_session, as_of=MONDAY, planning_days=6)
    route = week["routes"]["Dana"]

    for hours in route["day_hours"].values():
        assert hours["loop_miles"] <= MAX_DAY_LOOP_MILES and not hours["over_day_limit"]
    # One work day can't reach accounts in every direction: the rest are listed.
    listed = [u for u in week["unscheduled"] if u["detail"] == TOO_FAR_FOR_A_DAY]
    assert len(route["stops"]) + len(listed) == 7 and listed
    assert {u["reason_label"] for u in listed} == {"Daily distance limit"}


@pytest.mark.usefixtures("grade_on_as_of")
def test_a_saved_plan_flags_a_day_an_edit_made_too_long(db_session):
    rep = _rep(db_session)
    _account(db_session, rep, "Near", 5, 0)
    with patch.object(manager_control, "_today", return_value=MONDAY):
        plan = open_week(db_session)
        east = _account(db_session, rep, "Far east", 75, 90)
        west = _account(db_session, rep, "Far west", 75, 270)
        add_stop(db_session, plan.id, rep.id, east.id, day_date=MONDAY)
        add_stop(db_session, plan.id, rep.id, west.id, day_date=MONDAY)
        (monday,) = serialize_plan(db_session, plan)["days_by_rep"]["Dana"]

    assert monday["over_day_limit"] is True
    assert monday["loop_miles"] > MAX_DAY_LOOP_MILES and monday["day_limit_miles"] == MAX_DAY_LOOP_MILES
