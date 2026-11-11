"""SRS S-3.5, S-3.10: a manager sets each rep's week -- a standard week on
the Reps screen, and this week's days and hours on the Routes page -- and
route planning fits each rep's due accounts to it. Anything not set is
estimated from the rep's check-ins, and labelled so."""

from datetime import date, time, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db import rebuild_local
from app.db.base import Base, get_db
from app.db.models import Account, AccountType, Rep, RepDayOff, RepRole, RepWorkDay, Visit
from app.main import app
from app.services import manager_control
from app.services.cover import cover_suggestions
from app.services.manager_control import open_week, serialize_plan
from app.services.rep_schedule import DEFAULT_SCHEDULE, RepSchedule
from app.services.rep_week import (
    ESTIMATED,
    STANDARD,
    THIS_WEEK,
    InvalidWorkDayError,
    build_week,
    clear_work_day,
    rep_weeks,
    set_work_day,
    week_setup,
)
from app.services.reps import InvalidRepError, list_reps, set_day_off, set_standard_week
from app.services.routing import plan_week

MONDAY = date(2026, 8, 31)
WINDOW = [MONDAY + timedelta(days=i) for i in range(6)]  # Mon-Sat, as plans use
TUESDAY, WEDNESDAY, SATURDAY = WINDOW[1], WINDOW[2], WINDOW[5]
ESTIMATE = RepSchedule(weekdays=(0, 1, 2), stops_per_day=8, typical_stops_per_day=6, worked_days=40, inferred=True)


@pytest.fixture(autouse=True)
def _no_osrm():
    with (
        patch("app.services.routing.is_osrm_available", return_value=False),
        patch("app.services.manager_control.is_osrm_available", return_value=False),
    ):
        yield


@pytest.fixture()
def engine():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return engine


@pytest.fixture()
def db_session(engine):
    session = sessionmaker(bind=engine, autoflush=False)()
    yield session
    session.close()


def _rep(db, name="Dana"):
    rep = Rep(name=name, role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db.add(rep)
    db.commit()
    return rep


def _accounts(db, rep, count):
    for i in range(count):
        db.add(
            Account(
                name=f"{rep.name} stop {i}",
                account_type=AccountType.LIQUOR_STORE,
                city="Plant City",
                latitude=HOME_BASE_LAT + 0.01 * (i % 10),
                longitude=HOME_BASE_LON + 0.01 * (i // 10),
                rep=rep,
            )
        )
    db.commit()


# --- which week is used -------------------------------------------------------


def test_with_nothing_set_the_week_is_estimated_from_check_ins_and_says_so():
    week = build_week(WINDOW, ESTIMATE)

    assert week.dates == WINDOW[:3]
    assert {w.source for w in week.work_days} == {ESTIMATED}
    assert (week.stops_per_day, week.capacity) == (8, 24)
    assert week.days_estimated and week.stops_estimated
    assert "estimated from check-ins" in week.describe()


def test_a_standard_week_replaces_the_estimate():
    week = build_week(WINDOW, ESTIMATE, standard_weekdays=[0, 3, 5], max_stops_per_day=12)

    assert week.dates == [MONDAY, WINDOW[3], SATURDAY]
    assert {w.source for w in week.work_days} == {STANDARD}
    assert week.capacity == 36
    assert not week.days_estimated and not week.stops_estimated
    assert "estimated" not in week.describe()


def test_only_what_the_manager_left_unset_is_estimated():
    days_only = build_week(WINDOW, ESTIMATE, standard_weekdays=[0, 1, 2, 3, 4])
    assert (days_only.capacity, days_only.days_estimated, days_only.stops_estimated) == (40, False, True)
    assert "The stops a day are estimated" in days_only.describe()

    stops_only = build_week(WINDOW, ESTIMATE, max_stops_per_day=5)
    assert (stops_only.capacity, stops_only.days_estimated, stops_only.stops_estimated) == (15, True, False)


def test_this_weeks_setup_adds_a_day_with_its_hours_and_a_day_off_wins():
    extra = RepWorkDay(day=SATURDAY, start=time(9, 0), end=None)
    off_anyway = RepWorkDay(day=TUESDAY, start=time(10, 0), end=time(12, 0))

    week = build_week(
        WINDOW,
        ESTIMATE,
        days_off=[TUESDAY],
        set_days={SATURDAY: extra, TUESDAY: off_anyway},
        standard_end=time(16, 0),
    )

    assert week.dates == [MONDAY, WEDNESDAY, SATURDAY]
    saturday = week.work_days[-1]
    assert (saturday.source, saturday.start, saturday.end) == (THIS_WEEK, time(9, 0), time(16, 0))
    assert week.days_off == {TUESDAY}


def test_default_hours_come_from_the_policy():
    week = build_week(WINDOW, DEFAULT_SCHEDULE)

    assert {(w.start, w.end) for w in week.work_days} == {(time(8, 0), time(17, 0))}


def test_a_manager_set_week_with_no_days_in_the_window_plans_none():
    # A short window can miss every estimated day: its first day is used.
    assert build_week(WINDOW[3:], ESTIMATE).dates == [WINDOW[3]]
    # A manager's week is taken as it is.
    assert build_week(WINDOW[3:], ESTIMATE, standard_weekdays=[0]).dates == []


# --- setting it -----------------------------------------------------------------


def test_a_standard_week_is_checked_before_it_is_saved(db_session):
    rep = _rep(db_session)

    for bad in (
        {"weekdays": []},
        {"weekdays": [6]},
        {"start": time(17, 0), "end": time(9, 0)},
        {"start": time(18, 0)},  # after the default 17:00 end
        {"max_stops_per_day": 0},
        {"max_stops_per_day": 41},
    ):
        args = {"weekdays": None, "start": None, "end": None, "max_stops_per_day": None, **bad}
        with pytest.raises(InvalidRepError):
            set_standard_week(db_session, rep.id, **args)

    saved = set_standard_week(db_session, rep.id, [2, 0, 0], time(7, 30), time(15, 0), 9)
    assert saved["standard_week"] | {"default_start": None, "default_end": None} == {
        "weekdays": [0, 2],
        "start": "07:30",
        "end": "15:00",
        "max_stops_per_day": 9,
        "default_start": None,
        "default_end": None,
    }
    cleared = set_standard_week(db_session, rep.id, None, None, None, None)
    assert cleared["standard_week"]["weekdays"] is None


def test_the_reps_screen_shows_the_check_in_suggestion(db_session):
    rep = _rep(db_session)
    account = Account(name="A", account_type=AccountType.BAR, city="Dover", rep=rep)
    db_session.add(account)
    # Mondays and Wednesdays for six weeks, 3 stops each.
    for week in range(6):
        for weekday in (0, 2):
            for _ in range(3):
                db_session.add(
                    Visit(
                        account=account,
                        rep=rep,
                        visit_date=MONDAY - timedelta(weeks=week + 1, days=-weekday),
                        sale_amount=50.0,
                    )
                )
    db_session.commit()

    (listed,) = list_reps(db_session, as_of=MONDAY)

    assert listed["estimated_week"]["weekdays"] == [0, 2]
    assert listed["estimated_week"]["stops_per_day"] == 3
    assert listed["estimated_week"]["from_check_ins"] is True
    assert listed["standard_week"]["weekdays"] is None
    assert (listed["standard_week"]["default_start"], listed["standard_week"]["default_end"]) == ("08:00", "17:00")


def test_setting_a_day_off_working_or_back_to_standard(db_session):
    rep = _rep(db_session)
    set_standard_week(db_session, rep.id, [0, 1, 2, 3, 4], None, None, None)

    set_work_day(db_session, rep.id, TUESDAY, working=False)
    assert [d.day for d in rep.days_off] == [TUESDAY]

    # Working a usual day at the standard hours is no override at all.
    set_work_day(db_session, rep.id, TUESDAY, working=True, start=time(8, 0), end=time(17, 0))
    assert (rep.days_off, rep.work_days) == ([], [])

    set_work_day(db_session, rep.id, SATURDAY, working=True)
    set_work_day(db_session, rep.id, WEDNESDAY, working=True, start=time(10, 0))
    assert sorted((w.day, w.start, w.end) for w in rep.work_days) == [(WEDNESDAY, time(10, 0), None), (SATURDAY, None, None)]

    # A day off replaces the day's hours; clearing goes back to the standard week.
    set_day_off(db_session, rep.id, WEDNESDAY, off=True)
    assert [w.day for w in rep.work_days] == [SATURDAY]
    clear_work_day(db_session, rep.id, WEDNESDAY)
    clear_work_day(db_session, rep.id, SATURDAY)
    assert (rep.days_off, rep.work_days) == ([], [])


def test_a_work_day_must_be_monday_to_saturday_and_end_after_it_starts(db_session):
    rep = _rep(db_session)

    with pytest.raises(InvalidWorkDayError):
        set_work_day(db_session, rep.id, MONDAY + timedelta(days=6), working=True)
    with pytest.raises(InvalidWorkDayError):
        set_work_day(db_session, rep.id, MONDAY, working=True, start=time(12, 0), end=time(11, 0))


# --- planning follows it --------------------------------------------------------


def test_route_planning_fits_stops_to_the_manager_set_week(db_session):
    """TC-3.5: capacity is the rep's work days times their stops a day."""
    rep = _rep(db_session)
    _accounts(db_session, rep, 30)
    set_standard_week(db_session, rep.id, [0, 2], None, None, 4)
    set_work_day(db_session, rep.id, SATURDAY, working=True)

    week = plan_week(db_session, as_of=MONDAY, planning_days=6)
    route = week["routes"]["Dana"]

    assert route["capacity"] == 12 and route["estimated"] is False
    assert {s["day_date"] for s in route["stops"]} == {MONDAY.isoformat(), WEDNESDAY.isoformat(), SATURDAY.isoformat()}
    assert len(route["stops"]) == 12
    over = [u for u in week["unscheduled"] if u["reason"] == "over_capacity"]
    assert len(over) == 18
    assert over[0]["detail"] == "The rep's week is full (12 stops); higher-priority accounts come first."


def test_with_nothing_set_the_route_is_labelled_estimated(db_session):
    _accounts(db_session, _rep(db_session), 3)

    route = plan_week(db_session, as_of=MONDAY, planning_days=6)["routes"]["Dana"]

    assert route["estimated"] is True
    assert "estimated from check-ins" in route["schedule"]


def test_a_shortened_week_lowers_capacity(db_session):
    rep = _rep(db_session)
    _accounts(db_session, rep, 60)
    set_standard_week(db_session, rep.id, [0, 1, 2, 3, 4], None, None, 10)
    assert plan_week(db_session, as_of=MONDAY, planning_days=6)["routes"]["Dana"]["capacity"] == 50

    set_work_day(db_session, rep.id, TUESDAY, working=False)
    set_work_day(db_session, rep.id, WEDNESDAY, working=False)

    route = plan_week(db_session, as_of=MONDAY, planning_days=6)["routes"]["Dana"]
    assert route["capacity"] == 30
    assert not {TUESDAY.isoformat(), WEDNESDAY.isoformat()} & {s["day_date"] for s in route["stops"]}


@pytest.mark.usefixtures("grade_on_as_of")
def test_a_saved_plan_flags_a_day_the_rep_is_not_set_to_work(db_session):
    rep = _rep(db_session)
    _accounts(db_session, rep, 3)
    with patch.object(manager_control, "_today", return_value=MONDAY):
        plan = open_week(db_session)
        set_standard_week(db_session, rep.id, [3, 4], None, None, 6)
        days = serialize_plan(db_session, plan)["days_by_rep"]["Dana"]

    assert days[0]["day_date"] == MONDAY.isoformat()
    assert days[0]["is_usual_work_day"] is False
    assert days[0]["usual_max_stops"] == 6


def test_cover_suggestions_only_use_days_the_other_rep_works(db_session):
    owner, helper = _rep(db_session, "Owner"), _rep(db_session, "Helper")
    _accounts(db_session, owner, 1)
    account = db_session.query(Account).one()
    set_standard_week(db_session, helper.id, [3], None, None, 5)
    with patch.object(manager_control, "_today", return_value=MONDAY):
        plan = open_week(db_session)

    weeks = rep_weeks(db_session, MONDAY, 7)
    (suggestion,) = cover_suggestions(plan, [account], [owner, helper], weeks, MONDAY).values()
    assert suggestion["rep_name"] == "Helper" and suggestion["day_date"] == WINDOW[3].isoformat()

    set_work_day(db_session, helper.id, WINDOW[3], working=False)
    weeks = rep_weeks(db_session, MONDAY, 7)
    assert cover_suggestions(plan, [account], [owner, helper], weeks, MONDAY) == {account.id: None}


def test_the_setup_grid_lists_active_reps_with_each_days_source(db_session):
    dana, left = _rep(db_session), _rep(db_session, "Left")
    left.is_active = False
    db_session.commit()
    set_standard_week(db_session, dana.id, [0, 1], time(9, 0), None, 7)
    set_work_day(db_session, dana.id, TUESDAY, working=False)
    set_work_day(db_session, dana.id, SATURDAY, working=True, end=time(13, 0))

    (row,) = week_setup(db_session, MONDAY, 6)

    assert (row["rep_name"], row["capacity"], row["stops_per_day"]) == ("Dana", 14, 7)
    assert (row["days_estimated"], row["stops_estimated"]) == (False, False)
    assert [(d["working"], d["source"], d["start"], d["end"]) for d in row["days"]] == [
        (True, "standard", "09:00", "17:00"),
        (False, "day_off", "09:00", "17:00"),
        (False, None, "09:00", "17:00"),
        (False, None, "09:00", "17:00"),
        (False, None, "09:00", "17:00"),
        (True, "this_week", "09:00", "13:00"),
    ]


def test_a_rebuild_keeps_each_reps_week(monkeypatch, engine):
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(rebuild_local, "SessionLocal", sessions)
    db = sessions()
    rep = _rep(db)
    set_standard_week(db, rep.id, [0, 3], time(7, 0), time(15, 0), 8)
    set_work_day(db, rep.id, SATURDAY, working=True, start=time(9, 0))
    set_day_off(db, rep.id, MONDAY, off=True)
    db.close()

    saved = rebuild_local.save_reps()
    db = sessions()
    db.query(RepWorkDay).delete()
    db.query(RepDayOff).delete()
    db.query(Rep).delete()
    db.commit()
    db.close()
    rebuild_local.restore_reps(saved)

    db = sessions()
    restored = db.query(Rep).one()
    assert (restored.standard_weekdays, restored.standard_start, restored.standard_end, restored.max_stops_per_day) == (
        [0, 3],
        time(7, 0),
        time(15, 0),
        8,
    )
    assert [(w.day, w.start) for w in restored.work_days] == [(SATURDAY, time(9, 0))]
    assert [d.day for d in restored.days_off] == [MONDAY]
    db.close()


# --- the API --------------------------------------------------------------------


@pytest.fixture()
def client(engine):
    sessions = sessionmaker(bind=engine)

    def override_get_db():
        db = sessions()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_the_week_endpoints(client, db_session):
    rep_id = _rep(db_session).id

    shown = client.get("/api/reps/week", params={"day": WEDNESDAY.isoformat()}).json()
    assert shown["week_start"] == MONDAY.isoformat()
    assert [d["day_date"] for d in shown["reps"][0]["days"]] == [d.isoformat() for d in WINDOW]

    off = client.put(f"/api/reps/{rep_id}/week/{TUESDAY}", json={"working": False}).json()
    assert off["reps"][0]["days"][1]["source"] == "day_off"
    saturday = client.put(f"/api/reps/{rep_id}/week/{SATURDAY}", json={"working": True, "start": "09:00", "end": "12:00"})
    assert saturday.json()["reps"][0]["days"][5] | {"day_date": None} == {
        "day_date": None,
        "working": True,
        "start": "09:00",
        "end": "12:00",
        "source": "this_week",
    }
    back = client.delete(f"/api/reps/{rep_id}/week/{TUESDAY}").json()
    assert back["reps"][0]["days"][1]["source"] == "estimated"

    assert client.put(f"/api/reps/{rep_id}/week/{SATURDAY}", json={"working": True, "start": "13:00", "end": "12:00"}).status_code == 422
    assert client.put(f"/api/reps/999/week/{SATURDAY}", json={"working": False}).status_code == 404

    standard = client.put(
        f"/api/reps/{rep_id}/standard-week", json={"weekdays": [0, 1], "start": "07:00", "end": None, "max_stops_per_day": 6}
    )
    assert standard.status_code == 200 and standard.json()["standard_week"]["weekdays"] == [0, 1]
    assert client.put(f"/api/reps/{rep_id}/standard-week", json={"weekdays": [6]}).status_code == 422
    assert client.put("/api/reps/999/standard-week", json={}).status_code == 404
