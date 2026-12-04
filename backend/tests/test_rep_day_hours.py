"""SRS S-3.5, S-3.11: each rep's day runs in their own hours -- planned
arrivals start at their start time, and a day must be back at Keel Farms
by their end time; what no day has time for is listed as Over Capacity."""

from datetime import date, time, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.base import Base
from app.db.models import Account, AccountType, Rep, RepRole
from app.services import arrival, manager_control
from app.services.arrival import back_at
from app.services.cover import cover_suggestions
from app.services.distance import haversine_miles
from app.services.manager_control import open_week, serialize_plan
from app.services.rep_week import WorkDay, rep_weeks, set_work_day
from app.services.reps import set_standard_week
from app.services.routing import NOT_ENOUGH_HOURS, _fit_days, plan_week

MONDAY = date(2026, 8, 31)
TUESDAY, THURSDAY = MONDAY + timedelta(days=1), MONDAY + timedelta(days=3)
MILES_PER_DEGREE_LAT = haversine_miles(0, 0, 1, 0)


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


def _rep(db, name="Dana", weekdays=(0,), start=None, end=None):
    rep = Rep(name=name, role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db.add(rep)
    db.commit()
    set_standard_week(db, rep.id, list(weekdays), start, end, 10)
    return rep


def _stores(db, rep, count, miles_north=5.0, **restrictions):
    """`count` never-visited stores (always due) a few hundred feet apart,
    `miles_north` of Keel Farms: about 9 minutes' drive out at 35 mph."""
    accounts = [
        Account(
            name=f"{rep.name} store {i}",
            account_type=AccountType.LIQUOR_STORE,
            city="Plant City",
            latitude=HOME_BASE_LAT + miles_north / MILES_PER_DEGREE_LAT + 0.0005 * i,
            longitude=HOME_BASE_LON,
            rep=rep,
            **restrictions,
        )
        for i in range(count)
    ]
    db.add_all(accounts)
    db.commit()
    return accounts


def _minutes(label: str) -> int:
    clock, suffix = label.split()
    hours, minutes = (int(x) for x in clock.split(":"))
    return (hours % 12 + (12 if suffix == "pm" else 0)) * 60 + minutes


def test_back_at_adds_the_last_stop_and_the_drive_home():
    stops = [{}, {}]
    # 35 mi out = 60 min, 20 at the stop, 0 to the next, 20 there, 35 mi home.
    assert back_at(stops, [35.0, 0.0], 35.0, time(8, 0)) == 8 * 60 + 60 + 20 + 20 + 60
    assert back_at([], [], 0.0, time(9, 30)) == 9 * 60 + 30


def test_arrivals_start_at_the_reps_own_start_time(db_session):
    rep = _rep(db_session, start=time(10, 0))
    _stores(db_session, rep, 2)

    route = plan_week(db_session, as_of=MONDAY, planning_days=6)["routes"]["Dana"]

    assert route["stops"][0]["arrival_time"] == "10:09 am"
    hours = route["day_hours"][MONDAY.isoformat()]
    assert (hours["start"], hours["end"], hours["runs_past_end"]) == ("10:00 am", "5:00 pm", False)


def test_a_short_day_sends_its_lowest_priority_stops_to_another_day(db_session):
    """TC-3.5: no day runs past the rep's end time."""
    rep = _rep(db_session, weekdays=(0, 1))
    _stores(db_session, rep, 6)
    # 90 minutes: out 9, three stops of 20, back 9 -- a fourth doesn't fit.
    set_work_day(db_session, rep.id, MONDAY, working=True, end=time(9, 30))

    week = plan_week(db_session, as_of=MONDAY, planning_days=6)
    route = week["routes"]["Dana"]

    assert len(route["stops"]) == 6 and week["unscheduled"] == []
    assert sum(s["day_date"] == MONDAY.isoformat() for s in route["stops"]) <= 3
    for hours in route["day_hours"].values():
        assert not hours["runs_past_end"]
    assert _minutes(route["day_hours"][MONDAY.isoformat()]["back_at"]) <= 9 * 60 + 30


def test_what_no_day_has_time_for_is_listed_as_over_capacity(db_session):
    rep = _rep(db_session, start=time(8, 0), end=time(9, 0))
    _stores(db_session, rep, 10)

    week = plan_week(db_session, as_of=MONDAY, planning_days=6)

    # Room for 10 stops by count, but an hour only fits two.
    assert len(week["routes"]["Dana"]["stops"]) == 2
    assert [(u["reason"], u["reason_label"], u["detail"]) for u in week["unscheduled"]] == [
        ("over_capacity", "Working hours", NOT_ENOUGH_HOURS)
    ] * 8


def test_a_day_that_fits_in_straight_miles_but_not_by_road_gives_up_a_stop():
    north = HOME_BASE_LAT + 5 / MILES_PER_DEGREE_LAT
    stops = [
        {
            "account_name": f"Store {i}",
            "latitude": north + 0.0005 * i,
            "longitude": HOME_BASE_LON,
            "grade": "C" if i == 2 else "A",
            "due_date": MONDAY,
            "reason": "Due.",
            # Measured by road: a long way round the lake.
            "distance_from_previous_miles": 20.0 if i == 0 else 0.1,
        }
        for i in range(3)
    ]
    # Straight-line: 9 + 3 x 20 + 9 = 78 minutes. By road: 34 + 60 + 9 = 103.
    day = WorkDay(MONDAY, time(8, 0), time(9, 30), "standard")
    days = [(day, stops)]

    unplaced = _fit_days(days, 10, use_osrm=False, client=None)

    assert [s["account_name"] for s in unplaced] == ["Store 2"]  # the lowest priority
    assert unplaced[0]["unscheduled_detail"] == (
        "Not enough hours in the rep's week: by road, Mon Aug 31 would end after 9:30 am."
    )
    assert len(days[0][1]) == 2


def test_receiving_hours_are_checked_against_the_reps_own_start(db_session):
    early = _rep(db_session, "Early")
    late = _rep(db_session, "Late", start=time(10, 0))
    receiving = {"receiving_start": time(7, 0), "receiving_end": time(9, 0)}
    _stores(db_session, early, 1, **receiving)
    _stores(db_session, late, 1, **receiving)

    week = plan_week(db_session, as_of=MONDAY, planning_days=6)

    assert [s["arrival_time"] for s in week["routes"]["Early"]["stops"]] == ["8:09 am"]
    assert week["routes"]["Late"]["stops"] == []
    assert [(u["rep_name"], u["reason"]) for u in week["unscheduled"]] == [("Late", "delivery_restrictions")]


@pytest.mark.usefixtures("grade_on_as_of")
def test_a_saved_plan_flags_a_day_that_now_runs_past_the_reps_end(db_session):
    rep = _rep(db_session)
    _stores(db_session, rep, 3)
    with patch.object(manager_control, "_today", return_value=MONDAY):
        plan = open_week(db_session)
        fine = serialize_plan(db_session, plan)["days_by_rep"]["Dana"][0]
        set_work_day(db_session, rep.id, MONDAY, working=True, end=time(8, 30))
        shortened = serialize_plan(db_session, plan)["days_by_rep"]["Dana"][0]

    assert fine["day_date"] == MONDAY.isoformat()
    assert (fine["start"], fine["end"], fine["runs_past_end"]) == ("8:00 am", "5:00 pm", False)
    # Nothing moves on its own: the day is flagged for the manager.
    assert (shortened["end"], shortened["runs_past_end"]) == ("8:30 am", True)
    assert _minutes(shortened["back_at"]) > 8 * 60 + 30


def test_a_cover_suggestion_needs_time_left_in_the_other_reps_day(db_session):
    owner = _rep(db_session, "Owner")
    helper = _rep(db_session, "Helper", weekdays=(3,))
    (account,) = _stores(db_session, owner, 1)
    with patch.object(manager_control, "_today", return_value=MONDAY):
        plan = open_week(db_session)

    def suggestion():
        weeks = rep_weeks(db_session, MONDAY, 7)
        return cover_suggestions(plan, [account], [owner, helper], weeks, MONDAY)[account.id]

    assert suggestion()["day_date"] == THURSDAY.isoformat()
    # 9 minutes out, 20 there, 9 back: 15 minutes isn't enough.
    set_work_day(db_session, helper.id, THURSDAY, working=True, end=time(8, 15))
    assert suggestion() is None


def test_the_drive_and_stop_times_come_from_the_policy():
    assert (arrival.AVERAGE_SPEED_MPH, arrival.MINUTES_AT_STOP) == (35, 20)
