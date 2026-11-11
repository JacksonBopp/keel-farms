"""S-3.11 Receiving Hours and Blocked Days: planned arrival times
(arrival.py), and route generation keeping every stop off its account's
blocked days and inside its receiving hours (routing._respect_restrictions)."""

import random
from datetime import date, time, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.base import Base
from app.db.models import Account, AccountType, Rep, RepRole
from app.services import arrival
from app.services.arrival import arrivals, clock_label, too_late, window_label
from app.services.routing import generate_routes

MONDAY = date(2026, 8, 31)


@pytest.fixture(autouse=True)
def _force_haversine_fallback():
    with patch("app.services.routing.is_osrm_available", return_value=False):
        yield


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture()
def rep(db):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL)
    db.add(rep)
    db.flush()
    return rep


def _account(db, rep, name, lat=HOME_BASE_LAT + 0.05, lon=HOME_BASE_LON, **restrictions):
    account = Account(name=name, account_type=AccountType.BAR, city="Plant City", latitude=lat, longitude=lon, rep=rep, **restrictions)
    db.add(account)
    db.flush()
    return account


def _route(db):
    db.commit()
    return generate_routes(db, as_of=MONDAY, planning_days=7)["Test Rep"]


def _minutes(label: str) -> int:
    clock, suffix = label.split()
    hours, mins = map(int, clock.split(":"))
    return (hours % 12 + (12 if suffix == "pm" else 0)) * 60 + mins


# --- arrival times ----------------------------------------------------------


def test_a_day_starts_at_eight_and_each_leg_and_stop_takes_time():
    stops = [{}, {}]
    legs = [arrival.AVERAGE_SPEED_MPH, arrival.AVERAGE_SPEED_MPH / 2]  # an hour, then half an hour

    assert arrivals(stops, legs) == [9 * 60, 9 * 60 + arrival.MINUTES_AT_STOP + 30]


def test_a_rep_who_arrives_before_a_store_opens_waits():
    store = {"receiving_start": "10:00", "receiving_end": "14:00"}

    (when,) = arrivals([store], [1.0])

    assert when == 10 * 60
    assert not too_late(store, when)
    assert too_late(store, 14 * 60 + 1)


def test_times_read_like_a_clock():
    assert [clock_label(m) for m in (0, 9 * 60 + 5, 12 * 60, 13 * 60 + 40)] == ["12:00 am", "9:05 am", "12:00 pm", "1:40 pm"]
    assert window_label({"receiving_start": "09:00", "receiving_end": "14:30"}) == "9:00 am - 2:30 pm"
    assert window_label({}) is None


# --- route generation (TC-3.11.1) -------------------------------------------


def test_no_stop_lands_on_its_accounts_blocked_day(db, rep):
    for i in range(30):
        _account(db, rep, f"Stop {i}", HOME_BASE_LAT + 0.01 * (i % 6), HOME_BASE_LON + 0.01 * (i // 6))
    closed_mondays = _account(db, rep, "Closed Mondays", blocked_weekdays=[0])

    route = _route(db)

    (stop,) = [s for s in route["stops"] if s["account_name"] == "Closed Mondays"]
    assert date.fromisoformat(stop["day_date"]).weekday() != 0
    assert closed_mondays.id not in {s["account_id"] for s in route["overflow"]}


def test_a_store_that_receives_only_early_is_reached_in_time(db, rep):
    # Ten stops up the road; the farthest only takes deliveries until 9:00.
    for i in range(10):
        _account(db, rep, f"Stop {i}", HOME_BASE_LAT + 0.02 * i)
    _account(db, rep, "Early Store", HOME_BASE_LAT + 0.25, receiving_start=time(7, 0), receiving_end=time(9, 0))

    route = _route(db)

    (stop,) = [s for s in route["stops"] if s["account_name"] == "Early Store"]
    assert _minutes(stop["arrival_time"]) <= 9 * 60


def test_a_store_no_day_can_reach_in_time_is_listed_with_the_reason(db, rep):
    # 60+ miles out and only receiving until 8:30 -- no route starting at 8:00 gets there.
    _account(db, rep, "Too Far", HOME_BASE_LAT + 0.9, receiving_start=time(8, 0), receiving_end=time(8, 30))

    route = _route(db)

    assert route["stops"] == []
    (listed,) = route["overflow"]
    assert listed["reason"].startswith("Not scheduled: receives only 8:00 am - 8:30 am")


def test_every_stop_has_a_planned_arrival_time(db, rep):
    for i in range(5):
        _account(db, rep, f"Stop {i}", HOME_BASE_LAT + 0.02 * i)

    route = _route(db)

    times = [_minutes(s["arrival_time"]) for s in route["stops"]]
    assert times == sorted(times) and times[0] >= 8 * 60  # the first store is at the farm itself


@pytest.mark.parametrize("seed", range(10))
def test_generated_plans_never_break_a_restriction(db, rep, seed):
    """AC-3.11.1 across many random territories: zero stops on a blocked
    day or outside receiving hours."""
    rng = random.Random(seed)
    for i in range(40):
        restrictions = {}
        if rng.random() < 0.3:
            restrictions["blocked_weekdays"] = rng.sample(range(5), rng.randint(1, 3))
        if rng.random() < 0.4:
            opens = rng.randint(7, 12)
            restrictions["receiving_start"] = time(opens, 0)
            restrictions["receiving_end"] = time(min(opens + rng.randint(1, 5), 23), 0)
        _account(db, rep, f"Stop {i}", HOME_BASE_LAT + rng.uniform(-0.4, 0.4), HOME_BASE_LON + rng.uniform(-0.4, 0.4), **restrictions)

    route = _route(db)

    by_day: dict[str, list[dict]] = {}
    for stop in route["stops"]:
        by_day.setdefault(stop["day_date"], []).append(stop)
    for day, stops in by_day.items():
        stops.sort(key=lambda s: s["stop_order"])
        weekday = date.fromisoformat(day).weekday()
        for stop, when in zip(stops, arrivals(stops, [s["distance_from_previous_miles"] for s in stops]), strict=True):
            assert weekday not in stop["blocked_weekdays"], stop["account_name"]
            assert not too_late(stop, when), (stop["account_name"], clock_label(when))
            assert stop["arrival_time"] == clock_label(when)
    # Nothing vanished: every account is either scheduled or listed.
    assert len(route["stops"]) + len(route["overflow"]) == 40


def test_unrestricted_routes_are_unchanged(db, rep):
    """The common case takes the fast path: same stops, same order."""
    for i in range(12):
        _account(db, rep, f"Stop {i}", HOME_BASE_LAT + 0.01 * (i % 4), HOME_BASE_LON + 0.01 * (i // 4))
    route = _route(db)

    assert [s["stop_order"] for s in route["stops"]] == list(range(1, 13))
    assert route["overflow"] == []
    assert all(d.weekday() < 5 for d in (date.fromisoformat(s["day_date"]) for s in route["stops"]))
    assert MONDAY + timedelta(days=4) >= max(date.fromisoformat(s["day_date"]) for s in route["stops"])
