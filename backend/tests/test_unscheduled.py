"""SRS S-3.2 (every due account is a stop or listed with a reason), S-3.4
(nothing beyond the service radius is scheduled) and S-3.7 (what doesn't fit
is listed as Over Capacity, lowest priority first) -- for the saved weekly
plan and the suggested week."""

from datetime import date, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.base import Base
from app.db.models import Account, AccountType, Rep, RepRole, Visit
from app.services import manager_control
from app.services.account_management import set_account_active
from app.services.distance import haversine_miles
from app.services.manager_control import (
    add_stop,
    open_week,
    reset_plan,
    serialize_plan,
    suggest_week,
)
from app.services.reps import set_day_off
from app.services.routing import SERVICE_RADIUS_MILES

pytestmark = pytest.mark.usefixtures("grade_on_as_of")

TODAY = date(2026, 9, 3)  # a Thursday
WEEK_START = date(2026, 8, 31)  # its Monday
NEXT_WEEK = WEEK_START + timedelta(weeks=1)
MILES_PER_DEGREE_LAT = haversine_miles(0, 0, 1, 0)
# Grade order S-3.7 schedules in: A, B, New (TBD), C.
PRIORITY = {"A": 0, "B": 1, "TBD": 2, "C": 3}


@pytest.fixture(autouse=True)
def _pin_today_and_force_haversine():
    with (
        patch.object(manager_control, "_today", return_value=TODAY),
        patch("app.services.routing.is_osrm_available", return_value=False),
        patch("app.services.manager_control.is_osrm_available", return_value=False),
    ):
        yield


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False)()
    yield session
    session.close()


def _rep(db, name="Rep One", active=True):
    rep = Rep(name=name, role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1), is_active=active)
    db.add(rep)
    db.flush()
    return rep


# Sales over the 150-day window that land each grade (A >= $400/mo, B >= $240,
# C >= $60); a recent $130 visit 30 days ago makes every one of them due.
HISTORY_SALE = {"A": 2500.0, "B": 1200.0, "C": 300.0}


def _account(db, rep, name, grade, lat=HOME_BASE_LAT, lon=HOME_BASE_LON, miles_north=0.0):
    account = Account(
        name=name,
        account_type=AccountType.LIQUOR_STORE,
        city="Plant City",
        latitude=None if lat is None else lat + miles_north / MILES_PER_DEGREE_LAT,
        longitude=lon,
        rep=rep,
    )
    db.add(account)
    db.flush()
    if grade == "D":  # visited yesterday, sold nothing: no standing stop
        db.add(Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=1), sale_amount=0.0))
        db.add(Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=120), sale_amount=0.0))
    elif grade != "TBD":  # TBD = never visited, always due
        db.add(Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=30), sale_amount=130.0))
        db.add(Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=120), sale_amount=HISTORY_SALE[grade]))
    db.commit()
    return account


def _only_monday(db, rep, week_start=WEEK_START):
    """The rep is off Tuesday-Friday: one day of capacity (10 stops)."""
    for offset in range(1, 5):
        set_day_off(db, rep.id, week_start + timedelta(days=offset), True)


def _crowded_week(db):
    """12 due accounts for a rep with room for 10, plus one of each account
    that can't be routed, and a D account that isn't due."""
    rep = _rep(db)
    _only_monday(db, rep)
    accounts = {}
    for grade in ("A", "B", "TBD", "C"):
        for i in range(3):
            accounts[f"{grade}{i}"] = _account(db, rep, f"{grade} account {i}", grade, miles_north=1 + i)
    accounts["no_pin"] = _account(db, rep, "No pin", "B", lat=None)
    accounts["far"] = _account(db, rep, "Far away", "B", miles_north=SERVICE_RADIUS_MILES + 5)
    accounts["far"].override_interval_days = 30  # a pinned interval doesn't bring it back (S-3.4)
    former = _rep(db, "Former Rep", active=False)
    accounts["inactive_rep"] = _account(db, former, "Former rep's store", "B", miles_north=2)
    accounts["not_due"] = _account(db, rep, "Not due", "D", miles_north=3)
    db.commit()
    return rep, accounts


def _stop_ids(plan_dict):
    return [s["account_id"] for stops in plan_dict["routes"].values() for s in stops]


def test_every_due_account_is_a_stop_or_listed_with_a_reason_exactly_once(db_session):
    # TC-3.2.1 / AC-3.2.1
    _, accounts = _crowded_week(db_session)
    shown = serialize_plan(db_session, open_week(db_session))

    stops = _stop_ids(shown)
    listed = [u["account_id"] for u in shown["unscheduled"]]
    due = {a.id for key, a in accounts.items() if key != "not_due"}
    assert sorted(stops + listed) == sorted(due)  # each once, none missing
    assert accounts["not_due"].id not in stops + listed
    assert shown["newly_due"] == []  # nothing listed twice

    reasons = {u["account_name"]: (u["reason"], u["reason_label"], u["detail"]) for u in shown["unscheduled"]}
    assert reasons["No pin"][:2] == ("no_location", "No location")
    assert reasons["Far away"][:2] == ("outside_service_area", "Outside service area")
    assert reasons["Far away"][2] == f"{SERVICE_RADIUS_MILES + 5:.0f} mi from Keel Farms (limit {SERVICE_RADIUS_MILES:.0f})."
    assert reasons["Former rep's store"][:2] == ("rep_inactive", "Rep inactive")
    assert "Former Rep" in reasons["Former rep's store"][2]
    over = [u for u in shown["unscheduled"] if u["reason"] == "over_capacity"]
    assert len(over) == 2 and {u["reason_label"] for u in over} == {"Over Capacity"}
    assert over[0]["detail"] == "The rep's week is full (10 stops); higher-priority accounts come first."


def test_an_account_beyond_the_service_radius_is_not_scheduled_even_with_a_pinned_interval(db_session):
    # TC-3.4.1: an active, due account 85 miles out.
    rep = _rep(db_session)
    far = _account(db_session, rep, "Far away", "B", miles_north=85)
    far.override_interval_days = 7
    db_session.commit()

    shown = serialize_plan(db_session, open_week(db_session))

    assert far.id not in _stop_ids(shown)
    assert [(u["account_id"], u["reason"]) for u in shown["unscheduled"]] == [(far.id, "outside_service_area")]


def test_over_capacity_accounts_rank_below_every_scheduled_account_of_their_rep(db_session):
    # TC-3.7.1 / TC-3.7.2
    _, accounts = _crowded_week(db_session)
    shown = serialize_plan(db_session, open_week(db_session))
    grade_by_id = {a.id: key.rstrip("0123456789") for key, a in accounts.items()}

    scheduled = [PRIORITY[grade_by_id[i]] for i in _stop_ids(shown)]
    over = [u for u in shown["unscheduled"] if u["reason"] == "over_capacity"]
    assert all(PRIORITY[u["grade"]] >= max(scheduled) for u in over)
    assert {u["grade"] for u in over} == {"C"}
    # No A account is left out while a lower grade is in.
    assert all(accounts[f"A{i}"].id in _stop_ids(shown) for i in range(3))


def test_the_suggested_week_lists_the_same_unscheduled_accounts(db_session):
    _crowded_week(db_session)
    plan = serialize_plan(db_session, open_week(db_session))
    suggested = suggest_week(db_session)

    def key(rows):
        return [(u["account_id"], u["reason"], u["detail"]) for u in rows]

    assert key(suggested["unscheduled"]) == key(plan["unscheduled"])


def test_adding_an_unscheduled_account_moves_it_from_the_list_into_the_plan(db_session):
    rep, _ = _crowded_week(db_session)
    plan = open_week(db_session)
    over = next(u for u in serialize_plan(db_session, plan)["unscheduled"] if u["reason"] == "over_capacity")

    shown = serialize_plan(db_session, add_stop(db_session, plan.id, rep.id, over["account_id"]))

    assert over["account_id"] in _stop_ids(shown)
    assert over["account_id"] not in [u["account_id"] for u in shown["unscheduled"]]
    assert over["account_id"] not in [d["account_id"] for d in shown["newly_due"]]


def test_a_far_account_added_by_hand_is_flagged_on_its_stop(db_session):
    rep, accounts = _crowded_week(db_session)
    plan = open_week(db_session)

    shown = serialize_plan(db_session, add_stop(db_session, plan.id, rep.id, accounts["far"].id))

    far_stop = next(s for stops in shown["routes"].values() for s in stops if s["account_id"] == accounts["far"].id)
    assert far_stop["outside_service_area_miles"] == round(SERVICE_RADIUS_MILES + 5)
    near_stop = next(s for stops in shown["routes"].values() for s in stops if s["account_id"] != accounts["far"].id)
    assert near_stop["outside_service_area_miles"] is None


def test_a_listed_account_the_manager_deactivates_leaves_the_list(db_session):
    _, accounts = _crowded_week(db_session)
    plan = open_week(db_session)

    set_account_active(db_session, accounts["far"].id, False)

    assert accounts["far"].id not in [u["account_id"] for u in serialize_plan(db_session, plan)["unscheduled"]]


def test_reset_rebuilds_the_unscheduled_list(db_session):
    rep, _ = _crowded_week(db_session)
    plan = open_week(db_session)
    before = [(u["account_id"], u["reason"]) for u in serialize_plan(db_session, plan)["unscheduled"]]

    # The rep gets Tuesday back: room for everything that was over capacity.
    set_day_off(db_session, rep.id, WEEK_START + timedelta(days=1), False)
    after = serialize_plan(db_session, reset_plan(db_session, plan.id))["unscheduled"]

    assert [r for _, r in before].count("over_capacity") == 2
    assert [u["reason"] for u in after].count("over_capacity") == 0
    assert {u["account_id"] for u in after} == {i for i, r in before if r != "over_capacity"}


def test_an_account_over_capacity_two_weeks_running_is_flagged(db_session):
    rep, _ = _crowded_week(db_session)
    for offset in range(5):  # off all of next week: everything due is over capacity
        set_day_off(db_session, rep.id, NEXT_WEEK + timedelta(days=offset), True)
    first = serialize_plan(db_session, open_week(db_session))
    assert not any(u["over_capacity_last_week"] for u in first["unscheduled"])

    second = serialize_plan(db_session, open_week(db_session, NEXT_WEEK))

    left_out_twice = {u["account_id"] for u in first["unscheduled"] if u["reason"] == "over_capacity"} & {
        u["account_id"] for u in second["unscheduled"] if u["reason"] == "over_capacity"
    }
    assert left_out_twice
    flagged = {u["account_id"] for u in second["unscheduled"] if u["over_capacity_last_week"]}
    assert flagged == left_out_twice
    no_days = next(u for u in second["unscheduled"] if u["reason"] == "over_capacity")
    assert no_days["detail"] == "The rep has no work days available this week."


def test_an_account_that_comes_due_later_and_cannot_be_routed_says_why(db_session):
    rep = _rep(db_session)
    _account(db_session, rep, "Routable", "B", miles_north=1)
    plan = open_week(db_session)
    later = _account(db_session, rep, "New, no pin", "TBD", lat=None)

    newly_due = serialize_plan(db_session, plan)["newly_due"]

    assert [(d["account_id"], d["cannot_route"]) for d in newly_due] == [
        (later.id, "No location: No map location -- its address couldn't be placed on the map.")
    ]


def test_a_location_problem_comes_first_but_an_inactive_rep_is_still_mentioned(db_session):
    former = _rep(db_session, "Former Rep", active=False)
    no_pin = _account(db_session, former, "No pin, former rep", "A", lat=None)

    listed = serialize_plan(db_session, open_week(db_session))["unscheduled"]

    assert [(u["account_id"], u["reason"]) for u in listed] == [(no_pin.id, "no_location")]
    assert listed[0]["detail"].endswith("Its rep, Former Rep, is also marked inactive.")


def test_a_plan_saved_before_the_list_existed_says_it_was_not_recorded(db_session):
    rep = _rep(db_session)
    _account(db_session, rep, "Routable", "B", miles_north=1)
    plan = open_week(db_session)
    plan.unscheduled_recorded = False
    db_session.commit()

    assert serialize_plan(db_session, plan)["unscheduled"] is None
    assert serialize_plan(db_session, reset_plan(db_session, plan.id))["unscheduled"] == []
