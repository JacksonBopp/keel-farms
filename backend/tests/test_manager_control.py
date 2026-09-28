from datetime import date, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.base import Base
from app.db.models import Account, AccountType, PlanStatus, Rep, RepRole, Visit
from app.services.manager_control import (
    PlanApprovedError,
    PlanNotFoundError,
    StopNotFoundError,
    add_stop,
    approve_plan,
    create_plan,
    get_plan,
    remove_stop,
    reoptimize_plan,
    serialize_plan,
    update_stop,
)

TODAY = date(2026, 9, 3)


@pytest.fixture(autouse=True)
def _force_haversine_fallback():
    with (
        patch("app.services.routing.is_osrm_available", return_value=False),
        patch("app.services.manager_control.is_osrm_available", return_value=False),
    ):
        yield


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _make_due_account(db, rep, name, lat, lon):
    account = Account(
        name=name, account_type=AccountType.LIQUOR_STORE, city="Plant City", latitude=lat, longitude=lon, rep=rep
    )
    db.add(account)
    db.flush()
    # $130 avg (>= $120 target -> "maintain", 14-day interval), 30 days
    # ago -> well past due regardless of the planning window used below.
    db.add(Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=30), sale_amount=130.0))
    db.commit()
    return account


def test_create_plan_persists_generated_routes(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    _make_due_account(db_session, rep, "Account A", HOME_BASE_LAT, HOME_BASE_LON)

    plan = create_plan(db_session, as_of=TODAY, planning_days=7)

    assert plan.status == PlanStatus.DRAFT
    assert plan.id is not None
    stops = [s for s in plan.stops if s.rep.name == "Test Rep"]
    assert len(stops) == 1
    assert stops[0].locked is False
    assert stops[0].manually_added is False
    assert stops[0].stop_order == 1


def test_get_plan_raises_when_missing(db_session):
    with pytest.raises(PlanNotFoundError):
        get_plan(db_session, 999)


def test_add_stop_appends_and_can_be_positioned(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    account_a = _make_due_account(db_session, rep, "Account A", HOME_BASE_LAT, HOME_BASE_LON)
    account_b = Account(
        name="Manually Added Account",
        account_type=AccountType.BAR,
        city="Plant City",
        latitude=HOME_BASE_LAT + 0.02,
        longitude=HOME_BASE_LON,
        rep=rep,
    )
    db_session.add(account_b)
    db_session.flush()
    # Visited recently enough (on a 14-day "maintain" cadence) that it's
    # NOT due within the 7-day planning window below -- otherwise
    # generate_routes' "never visited -- always due" rule would already
    # include it in the initial plan, defeating the point of this test.
    db_session.add(
        Visit(account=account_b, rep=rep, visit_date=TODAY - timedelta(days=2), sale_amount=130.0)
    )
    db_session.commit()

    plan = create_plan(db_session, as_of=TODAY, planning_days=7)
    assert all(s.account_id != account_b.id for s in plan.stops)

    plan = add_stop(db_session, plan.id, rep.id, account_b.id, position=1)

    stops = sorted((s for s in plan.stops if s.rep_id == rep.id), key=lambda s: s.stop_order)
    assert [s.account_id for s in stops] == [account_b.id, account_a.id]
    assert stops[0].manually_added is True
    assert stops[0].stop_order == 1
    assert stops[1].stop_order == 2


def test_remove_stop_renumbers_remaining_stops(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    _make_due_account(db_session, rep, "Account A", HOME_BASE_LAT, HOME_BASE_LON)
    _make_due_account(db_session, rep, "Account B", HOME_BASE_LAT + 0.02, HOME_BASE_LON)

    plan = create_plan(db_session, as_of=TODAY, planning_days=7)
    stop_to_remove = plan.stops[0]

    plan = remove_stop(db_session, plan.id, stop_to_remove.id)

    remaining = sorted(plan.stops, key=lambda s: s.stop_order)
    assert len(remaining) == 1
    assert remaining[0].stop_order == 1


def test_remove_stop_raises_when_stop_not_in_plan(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    _make_due_account(db_session, rep, "Account A", HOME_BASE_LAT, HOME_BASE_LON)
    plan = create_plan(db_session, as_of=TODAY, planning_days=7)

    with pytest.raises(StopNotFoundError):
        remove_stop(db_session, plan.id, 999)


def test_update_stop_can_lock_and_move(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    _make_due_account(db_session, rep, "Account A", HOME_BASE_LAT, HOME_BASE_LON)
    _make_due_account(db_session, rep, "Account B", HOME_BASE_LAT + 0.02, HOME_BASE_LON)

    plan = create_plan(db_session, as_of=TODAY, planning_days=7)
    ordered = sorted(plan.stops, key=lambda s: s.stop_order)
    first_stop, second_stop = ordered[0], ordered[1]

    plan = update_stop(db_session, plan.id, first_stop.id, locked=True)
    assert next(s for s in plan.stops if s.id == first_stop.id).locked is True

    plan = update_stop(db_session, plan.id, second_stop.id, position=1)
    reordered = sorted(plan.stops, key=lambda s: s.stop_order)
    assert reordered[0].id == second_stop.id
    assert reordered[1].id == first_stop.id


def test_approve_plan_sets_status_and_timestamp(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    _make_due_account(db_session, rep, "Account A", HOME_BASE_LAT, HOME_BASE_LON)
    plan = create_plan(db_session, as_of=TODAY, planning_days=7)

    plan = approve_plan(db_session, plan.id)

    assert plan.status == PlanStatus.APPROVED
    assert plan.approved_at is not None


@pytest.mark.parametrize(
    "mutate",
    [
        lambda db, plan_id, stop_id: add_stop(db, plan_id, 1, 1),
        lambda db, plan_id, stop_id: update_stop(db, plan_id, stop_id, locked=True),
        lambda db, plan_id, stop_id: remove_stop(db, plan_id, stop_id),
        lambda db, plan_id, stop_id: reoptimize_plan(db, plan_id),
        lambda db, plan_id, stop_id: approve_plan(db, plan_id),
    ],
)
def test_mutations_are_rejected_once_a_plan_is_approved(db_session, mutate):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    _make_due_account(db_session, rep, "Account A", HOME_BASE_LAT, HOME_BASE_LON)
    plan = create_plan(db_session, as_of=TODAY, planning_days=7)
    stop_id = plan.stops[0].id
    approve_plan(db_session, plan.id)

    with pytest.raises(PlanApprovedError):
        mutate(db_session, plan.id, stop_id)


def test_reoptimize_preserves_locked_stop_position_and_reorders_the_rest(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()

    # Laid out along a line north of home base, 1..5 "mi" out -- natural
    # nearest-neighbor order (from home base, and from account 3 onward)
    # is exactly Account 1..5 in order.
    accounts = [
        _make_due_account(db_session, rep, f"Account {i}", HOME_BASE_LAT + i * 0.015, HOME_BASE_LON)
        for i in range(1, 6)
    ]

    plan = create_plan(db_session, as_of=TODAY, planning_days=7)
    ordered = sorted(plan.stops, key=lambda s: s.stop_order)
    assert [s.account_id for s in ordered] == [a.id for a in accounts]

    # Lock the middle account (3rd) in place, then scramble the pair on
    # each side of it (1<->2, 4<->5) -- each swap stays entirely on its
    # own side, so the locked stop's stop_order (3) shouldn't move.
    locked_stop = next(s for s in plan.stops if s.account_id == accounts[2].id)
    update_stop(db_session, plan.id, locked_stop.id, locked=True)
    stop_2 = next(s for s in plan.stops if s.account_id == accounts[1].id)
    stop_5 = next(s for s in plan.stops if s.account_id == accounts[4].id)
    update_stop(db_session, plan.id, stop_2.id, position=1)  # -> [A2, A1, A3*, A4, A5]
    update_stop(db_session, plan.id, stop_5.id, position=4)  # -> [A2, A1, A3*, A5, A4]

    scrambled = sorted(plan.stops, key=lambda s: s.stop_order)
    assert [s.account_id for s in scrambled] == [
        accounts[1].id,
        accounts[0].id,
        accounts[2].id,
        accounts[4].id,
        accounts[3].id,
    ]
    assert next(s for s in scrambled if s.account_id == accounts[2].id).stop_order == 3

    plan = reoptimize_plan(db_session, plan.id)

    reordered = sorted(plan.stops, key=lambda s: s.stop_order)
    locked_index = next(i for i, s in enumerate(reordered) if s.account_id == accounts[2].id)
    # The locked stop kept its position (3rd) even though the unlocked
    # stops on both sides of it were scrambled beforehand.
    assert locked_index == 2
    assert reordered[locked_index].locked is True
    # And the scrambled stops on each side were re-optimized back into
    # correct distance order.
    assert [s.account_id for s in reordered] == [a.id for a in accounts]


def test_serialize_plan_groups_stops_by_rep(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    _make_due_account(db_session, rep, "Account A", HOME_BASE_LAT, HOME_BASE_LON)
    plan = create_plan(db_session, as_of=TODAY, planning_days=7)

    body = serialize_plan(plan)

    assert body["status"] == "draft"
    assert "Test Rep" in body["routes"]
    assert body["routes"]["Test Rep"][0]["account_name"] == "Account A"
