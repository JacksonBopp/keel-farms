from datetime import date, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.base import Base
from app.db.models import (
    Account,
    AccountType,
    ActivityType,
    PlanStatus,
    Rep,
    RepRole,
    RoutePlan,
    Visit,
)
from app.services import manager_control
from app.services.distance import haversine_miles
from app.services.manager_control import (
    PastWeekError,
    PlanApprovedError,
    PlanNotFoundError,
    StopLockedError,
    StopNotFoundError,
    WeekOutOfRangeError,
    add_stop,
    approve_plan,
    get_plan,
    list_weeks,
    open_week,
    remove_stop,
    reopen_plan,
    reoptimize_plan,
    reset_plan,
    restore_stop,
    serialize_plan,
    suggest_week,
    update_stop,
)
from app.services.reps import set_day_off

# Grading rules are tested on the exact date given (see conftest.grade_on_as_of).
pytestmark = pytest.mark.usefixtures("grade_on_as_of")

TODAY = date(2026, 9, 3)  # a Thursday
WEEK_START = date(2026, 8, 31)  # its Monday
NEXT_WEEK = WEEK_START + timedelta(weeks=1)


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
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture()
def rep(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    return rep


def _make_account(
    db, rep, name, lat=HOME_BASE_LAT, lon=HOME_BASE_LON, sale=130.0, days_ago: int | None = 30, history_sale=1200.0
):
    """days_ago=30 makes it well past due. `history_sale` backs an older
    visit (120 days ago -- inside grading's 150-day window but outside
    recommendation's 90-day one, so it raises the account's grade without
    touching avg_sale_per_stop) that by default lands it on Grade B's
    14-day "maintain" cadence; pass a bigger value for a Grade A/weekly
    account. Skipped along with the recent visit when days_ago is None
    (a never-visited account).
    """
    account = Account(name=name, account_type=AccountType.LIQUOR_STORE, city="Plant City", latitude=lat, longitude=lon, rep=rep)
    db.add(account)
    db.flush()
    if days_ago is not None:
        db.add(Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=days_ago), sale_amount=sale))
        db.add(Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=120), sale_amount=history_sale))
    db.commit()
    return account


def _active(plan):
    return sorted((s for s in plan.stops if not s.removed), key=lambda s: s.stop_order)


# --- Opening weeks ---------------------------------------------------------


def test_open_week_creates_a_draft_for_the_current_week_from_the_suggestion(db_session, rep):
    account = _make_account(db_session, rep, "Account A")

    plan = open_week(db_session)

    assert plan.week_start == WEEK_START
    assert plan.status == PlanStatus.DRAFT
    assert plan.created_at is not None and plan.updated_at is not None
    stops = _active(plan)
    assert [s.account_id for s in stops] == [account.id]
    assert stops[0].manually_added is False
    assert stops[0].original_stop_order == 1


def test_every_day_of_a_week_opens_the_same_plan(db_session, rep):
    _make_account(db_session, rep, "Account A")

    plan = open_week(db_session)
    sunday = open_week(db_session, WEEK_START + timedelta(days=6))
    monday = open_week(db_session, WEEK_START)

    assert sunday.id == plan.id == monday.id
    assert db_session.scalar(select(func.count()).select_from(RoutePlan)) == 1


def test_a_past_week_with_no_plan_is_not_created(db_session, rep):
    with pytest.raises(PlanNotFoundError):
        open_week(db_session, WEEK_START - timedelta(days=1))


def test_weeks_can_be_planned_up_to_two_ahead_but_no_further(db_session, rep):
    two_ahead = open_week(db_session, WEEK_START + timedelta(weeks=2))
    assert two_ahead.week_start == WEEK_START + timedelta(weeks=2)

    with pytest.raises(WeekOutOfRangeError):
        open_week(db_session, WEEK_START + timedelta(weeks=3))


def test_next_week_counts_this_weeks_planned_stops_as_visits(db_session, rep):
    weekly = _make_account(db_session, rep, "Weekly", sale=200.0, days_ago=7, history_sale=2500.0)
    biweekly = _make_account(db_session, rep, "Biweekly", lat=HOME_BASE_LAT + 0.02, days_ago=14)

    this_week = open_week(db_session)
    assert {s.account_id for s in _active(this_week)} == {weekly.id, biweekly.id}

    next_week = open_week(db_session, NEXT_WEEK)

    # Weekly comes due again a week after its planned visit; the 14-day
    # account isn't planned twice.
    assert {s.account_id for s in _active(next_week)} == {weekly.id}


def test_next_week_opens_after_a_never_visited_account_was_planned_this_week(db_session, rep):
    # A never-visited new account has no visit interval yet ("visit now").
    # Once this week's plan includes it, the following weeks must still
    # open -- they used to fail adding no interval to the planned visit.
    never_visited = _make_account(db_session, rep, "Never visited", days_ago=None)

    this_week = open_week(db_session)
    assert [s.account_id for s in _active(this_week)] == [never_visited.id]

    next_week = open_week(db_session, NEXT_WEEK)
    week_after = open_week(db_session, NEXT_WEEK + timedelta(weeks=1))
    suggest_week(db_session, NEXT_WEEK)
    serialize_plan(db_session, next_week)

    # Not planned again a week later: it waits for the new-account interval.
    assert never_visited.id not in {s.account_id for s in _active(next_week)}
    assert never_visited.id not in {s.account_id for s in _active(week_after)}


def test_a_stop_removed_this_week_is_still_due_next_week(db_session, rep):
    biweekly = _make_account(db_session, rep, "Biweekly", days_ago=14)
    this_week = open_week(db_session)
    remove_stop(db_session, this_week.id, _active(this_week)[0].id)

    next_week = open_week(db_session, NEXT_WEEK)

    assert {s.account_id for s in _active(next_week)} == {biweekly.id}


def test_suggest_week_matches_a_fresh_plan_and_saves_nothing(db_session, rep):
    _make_account(db_session, rep, "Account A", lat=HOME_BASE_LAT + 0.01)
    _make_account(db_session, rep, "Account B", lat=HOME_BASE_LAT + 0.02)

    suggestion = suggest_week(db_session)

    assert db_session.scalar(select(func.count()).select_from(RoutePlan)) == 0
    assert suggestion["week_start"] == WEEK_START.isoformat()
    stops = suggestion["routes"]["Test Rep"]
    assert [s["account_name"] for s in stops] == ["Account A", "Account B"]
    assert stops[0]["avg_sale_per_stop"] == 130.0
    assert suggestion["totals"]["overall"]["stops"] == 2
    assert suggestion["totals"]["overall"]["est_revenue"] == 260.0

    plan = open_week(db_session)
    assert [s["account_name"] for s in serialize_plan(db_session, plan)["routes"]["Test Rep"]] == [
        "Account A",
        "Account B",
    ]


def test_suggest_week_counts_this_weeks_plan_when_suggesting_next_week(db_session, rep):
    weekly = _make_account(db_session, rep, "Weekly", sale=200.0, days_ago=7, history_sale=2500.0)
    _make_account(db_session, rep, "Biweekly", lat=HOME_BASE_LAT + 0.02, days_ago=14)
    open_week(db_session)

    suggestion = suggest_week(db_session, NEXT_WEEK)

    assert [s["account_id"] for s in suggestion["routes"]["Test Rep"]] == [weekly.id]


def test_suggest_week_only_covers_this_week_and_the_weeks_ahead(db_session, rep):
    with pytest.raises(WeekOutOfRangeError):
        suggest_week(db_session, WEEK_START - timedelta(days=1))
    with pytest.raises(WeekOutOfRangeError):
        suggest_week(db_session, WEEK_START + timedelta(weeks=3))


def test_open_week_survives_another_request_opening_the_same_week_first(tmp_path):
    # Two requests for a week nobody has opened yet: both see "no plan",
    # then the second one's insert hits the unique week_start.
    engine = create_engine(f"sqlite:///{tmp_path / 'race.db'}")
    Base.metadata.create_all(engine)
    make_session = sessionmaker(bind=engine)
    db, rival = make_session(), make_session()
    try:
        test_rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
        db.add(test_rep)
        db.flush()
        _make_account(db, test_rep, "Account A")

        real_flush = db.flush

        def flush_after_the_rival_commits(*args, **kwargs):
            # Autoflush also lands here; wait for the flush that inserts the plan.
            if not any(isinstance(obj, RoutePlan) for obj in db.new):
                return real_flush(*args, **kwargs)
            db.flush = real_flush
            now = manager_control._now()
            rival.add(
                RoutePlan(week_start=WEEK_START, as_of=WEEK_START, status=PlanStatus.DRAFT, created_at=now, updated_at=now)
            )
            rival.commit()
            return real_flush(*args, **kwargs)

        db.flush = flush_after_the_rival_commits

        plan = open_week(db)

        assert plan.week_start == WEEK_START
        assert db.scalar(select(func.count()).select_from(RoutePlan)) == 1
    finally:
        db.close()
        rival.close()
        engine.dispose()


def _queries_to_reopen_a_week(account_count: int) -> int:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        test_rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
        db.add(test_rep)
        db.flush()
        for i in range(account_count):
            _make_account(db, test_rep, f"Account {i}", lat=HOME_BASE_LAT + 0.01 * i)
        open_week(db)
        db.expire_all()

        statements: list[str] = []
        event.listen(engine, "before_cursor_execute", lambda *args: statements.append(args[2]))
        body = serialize_plan(db, open_week(db))
        assert len(body["routes"]["Test Rep"]) == account_count
        return len(statements)
    finally:
        db.close()
        engine.dispose()


def test_reopening_a_week_does_not_query_once_per_stop():
    # The Routes page was slow because every stop cost several queries;
    # the count has to stay flat as a route grows.
    assert _queries_to_reopen_a_week(12) == _queries_to_reopen_a_week(3)


def test_get_plan_raises_when_missing(db_session):
    with pytest.raises(PlanNotFoundError):
        get_plan(db_session, 999)


def test_list_weeks_covers_this_week_and_the_plannable_weeks_ahead(db_session, rep):
    _make_account(db_session, rep, "Account A")
    plan = open_week(db_session)

    weeks = list_weeks(db_session)

    assert [w["week_start"] for w in weeks] == [
        WEEK_START.isoformat(),
        NEXT_WEEK.isoformat(),
        (WEEK_START + timedelta(weeks=2)).isoformat(),
    ]
    assert weeks[0]["plan_id"] == plan.id
    assert weeks[0]["status"] == "draft"
    assert weeks[0]["is_current"] is True
    assert weeks[1]["plan_id"] is None
    assert weeks[1]["status"] is None


def test_list_weeks_includes_past_weeks_that_have_a_plan(db_session, rep):
    _make_account(db_session, rep, "Account A")
    open_week(db_session)

    with patch.object(manager_control, "_today", return_value=TODAY + timedelta(weeks=1)):
        weeks = list_weeks(db_session)

    assert weeks[0]["week_start"] == WEEK_START.isoformat()
    assert weeks[0]["is_past"] is True


# --- Editing stops --------------------------------------------------------


def test_add_stop_appends_and_can_be_positioned(db_session, rep):
    account_a = _make_account(db_session, rep, "Account A")
    # Visited 2 days ago on a 14-day cadence -- not due this week, so not
    # already in the plan.
    account_b = _make_account(db_session, rep, "Account B", lat=HOME_BASE_LAT + 0.02, days_ago=2)
    plan = open_week(db_session)
    assert all(s.account_id != account_b.id for s in plan.stops)

    plan = add_stop(db_session, plan.id, rep.id, account_b.id, position=1)

    stops = _active(plan)
    assert [s.account_id for s in stops] == [account_b.id, account_a.id]
    assert stops[0].manually_added is True
    assert stops[0].original_stop_order is None
    assert [s.stop_order for s in stops] == [1, 2]


def test_add_stop_rejects_an_account_already_in_the_plan(db_session, rep):
    account = _make_account(db_session, rep, "Account A")
    plan = open_week(db_session)

    with pytest.raises(ValueError, match="already in this plan"):
        add_stop(db_session, plan.id, rep.id, account.id)


def test_add_stop_rejects_an_account_with_no_map_location(db_session, rep):
    _make_account(db_session, rep, "Account A")
    unlocated = Account(name="No Address", account_type=AccountType.BAR, city="Dover", rep=rep)
    db_session.add(unlocated)
    db_session.commit()
    plan = open_week(db_session)

    with pytest.raises(ValueError, match="no map location"):
        add_stop(db_session, plan.id, rep.id, unlocated.id)


def test_re_adding_a_removed_account_restores_the_same_stop(db_session, rep):
    account = _make_account(db_session, rep, "Account A")
    plan = open_week(db_session)
    stop_id = _active(plan)[0].id
    remove_stop(db_session, plan.id, stop_id)

    plan = add_stop(db_session, plan.id, rep.id, account.id)

    assert [s.id for s in _active(plan)] == [stop_id]
    assert len(plan.stops) == 1


def test_remove_hides_the_stop_and_renumbers_the_rest(db_session, rep):
    _make_account(db_session, rep, "Account A")
    _make_account(db_session, rep, "Account B", lat=HOME_BASE_LAT + 0.02)
    plan = open_week(db_session)
    first = _active(plan)[0]

    plan = remove_stop(db_session, plan.id, first.id)

    assert len(plan.stops) == 2  # kept, not deleted
    assert first.removed is True
    remaining = _active(plan)
    assert len(remaining) == 1
    assert remaining[0].stop_order == 1


def test_restore_brings_a_removed_stop_back_at_the_end(db_session, rep):
    _make_account(db_session, rep, "Account A")
    _make_account(db_session, rep, "Account B", lat=HOME_BASE_LAT + 0.02)
    plan = open_week(db_session)
    first = _active(plan)[0]
    remove_stop(db_session, plan.id, first.id)

    plan = restore_stop(db_session, plan.id, first.id)

    stops = _active(plan)
    assert len(stops) == 2
    assert stops[-1].id == first.id
    assert [s.stop_order for s in stops] == [1, 2]


def test_restore_rejects_a_stop_that_was_not_removed(db_session, rep):
    _make_account(db_session, rep, "Account A")
    plan = open_week(db_session)

    with pytest.raises(ValueError, match="isn't removed"):
        restore_stop(db_session, plan.id, _active(plan)[0].id)


def test_removed_or_missing_stops_cannot_be_edited(db_session, rep):
    _make_account(db_session, rep, "Account A")
    plan = open_week(db_session)
    stop_id = _active(plan)[0].id
    remove_stop(db_session, plan.id, stop_id)

    with pytest.raises(StopNotFoundError):
        update_stop(db_session, plan.id, stop_id, locked=True)
    with pytest.raises(StopNotFoundError):
        remove_stop(db_session, plan.id, 999)


def test_update_stop_can_lock_and_move(db_session, rep):
    _make_account(db_session, rep, "Account A")
    _make_account(db_session, rep, "Account B", lat=HOME_BASE_LAT + 0.02)
    plan = open_week(db_session)
    first, second = _active(plan)

    plan = update_stop(db_session, plan.id, first.id, locked=True)
    assert first.locked is True

    plan = update_stop(db_session, plan.id, second.id, position=1)
    assert [s.id for s in _active(plan)] == [second.id, first.id]


def test_a_locked_stop_cannot_be_moved_by_hand(db_session, rep):
    plan = _two_day_plan(db_session, rep)
    tuesday = _by_day(plan)[TUESDAY]
    locked = tuesday[1]
    update_stop(db_session, plan.id, locked.id, locked=True)
    before = [(s.id, s.day_date, s.stop_order) for s in _active(plan)]

    with pytest.raises(StopLockedError, match="unlock it before you move it"):
        update_stop(db_session, plan.id, locked.id, position=locked.stop_order - 1)
    with pytest.raises(StopLockedError):
        update_stop(db_session, plan.id, locked.id, day_date=MONDAY)
    # Asking to keep it locked while moving it is refused the same way.
    with pytest.raises(StopLockedError):
        update_stop(db_session, plan.id, locked.id, locked=True, day_date=FRIDAY)

    assert [(s.id, s.day_date, s.stop_order) for s in _active(plan)] == before
    assert locked.locked is True


def test_a_locked_stop_cannot_be_removed(db_session, rep):
    _make_account(db_session, rep, "Account A")
    plan = open_week(db_session)
    stop = _active(plan)[0]
    update_stop(db_session, plan.id, stop.id, locked=True)

    with pytest.raises(StopLockedError, match="unlock it before you remove it"):
        remove_stop(db_session, plan.id, stop.id)

    assert stop.removed is False
    assert stop.locked is True


def test_a_stop_can_be_moved_or_removed_once_unlocked(db_session, rep):
    plan = _two_day_plan(db_session, rep)
    first, second = _by_day(plan)[MONDAY][:2]
    update_stop(db_session, plan.id, first.id, locked=True)
    update_stop(db_session, plan.id, second.id, locked=True)

    # Unlocking in the same call as the move lets it through.
    plan = update_stop(db_session, plan.id, first.id, locked=False, day_date=TUESDAY)
    assert first.locked is False
    assert _by_day(plan)[TUESDAY][-1].id == first.id

    update_stop(db_session, plan.id, second.id, locked=False)
    plan = remove_stop(db_session, plan.id, second.id)
    assert second.removed is True


def test_locking_a_stop_that_is_not_moving_is_still_allowed(db_session, rep):
    _make_account(db_session, rep, "Account A")
    plan = open_week(db_session)
    stop = _active(plan)[0]
    update_stop(db_session, plan.id, stop.id, locked=True)

    # Re-sending the lock, or a "move" to the day it's already on, isn't a move.
    update_stop(db_session, plan.id, stop.id, locked=True, day_date=stop.day_date)

    assert stop.locked is True


def test_stops_are_sales_visits_unless_labeled_otherwise(db_session, rep):
    """S-4.10 / TC-4.10.1: a manager labels stops as deliveries or brand
    ambassador activities; the label shows in the plan and changes no route."""
    _make_account(db_session, rep, "Account A")
    _make_account(db_session, rep, "Account B", lat=HOME_BASE_LAT + 0.02)
    plan = open_week(db_session)
    first, _second = _active(plan)
    added = _make_account(db_session, rep, "Account C", lat=HOME_BASE_LAT + 0.04)
    assert first.activity_type == ActivityType.SALES_VISIT
    order_before = [s.id for s in _active(plan)]

    update_stop(db_session, plan.id, first.id, activity_type=ActivityType.DELIVERY)
    plan = add_stop(db_session, plan.id, rep.id, added.id, activity_type=ActivityType.BRAND_AMBASSADOR)

    by_account = {s["account_name"]: s["activity_type"] for s in serialize_plan(db_session, plan)["routes"]["Test Rep"]}
    assert by_account == {"Account A": "delivery", "Account B": "sales_visit", "Account C": "brand_ambassador"}
    assert [s.id for s in _active(plan)][:2] == order_before


def test_each_stop_carries_what_a_route_sheet_prints(db_session, rep):
    """Printed route sheets show where each stop is and why it's due: its
    street address, ZIP, grade and last visit."""
    with_address = _make_account(db_session, rep, "Account A", days_ago=20)
    with_address.street_address = "1 Example St"
    with_address.zip_code = "33563"
    _make_account(db_session, rep, "Account B", lat=HOME_BASE_LAT + 0.02, days_ago=None)
    db_session.commit()

    stops = {s["account_name"]: s for s in serialize_plan(db_session, open_week(db_session))["routes"]["Test Rep"]}

    a, b = stops["Account A"], stops["Account B"]
    assert (a["street_address"], a["zip_code"]) == ("1 Example St", "33563")
    assert a["last_visit_date"] == (TODAY - timedelta(days=20)).isoformat()
    assert a["grade"] in {"A", "B", "C"}
    # Never visited, no address on file: nulls, and a new account's grade.
    assert (b["street_address"], b["zip_code"], b["last_visit_date"]) == (None, None, None)
    assert b["grade"] == "TBD"


def test_a_locked_stop_can_still_be_relabeled(db_session, rep):
    _make_account(db_session, rep, "Account A")
    plan = open_week(db_session)
    stop = _active(plan)[0]
    update_stop(db_session, plan.id, stop.id, locked=True)

    update_stop(db_session, plan.id, stop.id, activity_type=ActivityType.DELIVERY)

    assert (stop.locked, stop.activity_type) == (True, ActivityType.DELIVERY)


def test_an_approved_plan_cannot_be_relabeled(db_session, rep):
    _make_account(db_session, rep, "Account A")
    plan = open_week(db_session)
    stop = _active(plan)[0]
    approve_plan(db_session, plan.id)

    with pytest.raises(PlanApprovedError):
        update_stop(db_session, plan.id, stop.id, activity_type=ActivityType.DELIVERY)
    assert stop.activity_type == ActivityType.SALES_VISIT


def test_edits_update_last_edited(db_session, rep):
    _make_account(db_session, rep, "Account A")
    plan = open_week(db_session)
    before = plan.updated_at

    plan = update_stop(db_session, plan.id, _active(plan)[0].id, locked=True)

    assert plan.updated_at >= before


def test_reoptimize_preserves_locked_stop_position_and_reorders_the_rest(db_session, rep):
    # Laid out along a line north of home base -- natural nearest-neighbor
    # order is exactly Account 1..5.
    accounts = [
        _make_account(db_session, rep, f"Account {i}", lat=HOME_BASE_LAT + i * 0.015) for i in range(1, 6)
    ]
    plan = open_week(db_session)
    assert [s.account_id for s in _active(plan)] == [a.id for a in accounts]

    # Lock the middle stop, then scramble the pair on each side of it.
    by_account = {s.account_id: s for s in plan.stops}
    update_stop(db_session, plan.id, by_account[accounts[2].id].id, locked=True)
    update_stop(db_session, plan.id, by_account[accounts[1].id].id, position=1)  # [A2, A1, A3*, A4, A5]
    update_stop(db_session, plan.id, by_account[accounts[4].id].id, position=4)  # [A2, A1, A3*, A5, A4]

    plan = reoptimize_plan(db_session, plan.id)

    reordered = _active(plan)
    assert reordered[2].account_id == accounts[2].id
    assert reordered[2].locked is True
    assert [s.account_id for s in reordered] == [a.id for a in accounts]


def test_reoptimize_ignores_removed_stops(db_session, rep):
    _make_account(db_session, rep, "Account A")
    removed_account = _make_account(db_session, rep, "Account B", lat=HOME_BASE_LAT + 0.02)
    plan = open_week(db_session)
    removed = next(s for s in plan.stops if s.account_id == removed_account.id)
    remove_stop(db_session, plan.id, removed.id)

    plan = reoptimize_plan(db_session, plan.id)

    assert removed.removed is True
    assert [s.stop_order for s in _active(plan)] == [1]


def test_reset_discards_every_edit(db_session, rep):
    account_a = _make_account(db_session, rep, "Account A")
    account_b = _make_account(db_session, rep, "Account B", lat=HOME_BASE_LAT + 0.02)
    extra = _make_account(db_session, rep, "Extra", lat=HOME_BASE_LAT + 0.04, days_ago=2)
    plan = open_week(db_session)
    first, second = _active(plan)
    update_stop(db_session, plan.id, first.id, locked=True)
    remove_stop(db_session, plan.id, second.id)
    add_stop(db_session, plan.id, rep.id, extra.id)

    plan = reset_plan(db_session, plan.id)

    stops = _active(plan)
    assert [s.account_id for s in stops] == [account_a.id, account_b.id]
    assert not any(s.locked or s.manually_added for s in stops)
    assert len(plan.stops) == 2


# --- Approval and read-only weeks -----------------------------------------


def test_approve_then_reopen(db_session, rep):
    _make_account(db_session, rep, "Account A")
    plan = open_week(db_session)

    plan = approve_plan(db_session, plan.id)
    assert plan.status == PlanStatus.APPROVED
    assert plan.approved_at is not None

    plan = reopen_plan(db_session, plan.id)
    assert plan.status == PlanStatus.DRAFT
    assert plan.approved_at is None


def test_only_an_approved_plan_can_be_reopened(db_session, rep):
    _make_account(db_session, rep, "Account A")
    plan = open_week(db_session)

    with pytest.raises(ValueError, match="Only an approved plan"):
        reopen_plan(db_session, plan.id)


MUTATIONS = [
    lambda db, plan_id, stop_id, rep_id: add_stop(db, plan_id, rep_id, 1),
    lambda db, plan_id, stop_id, rep_id: update_stop(db, plan_id, stop_id, locked=True),
    lambda db, plan_id, stop_id, rep_id: remove_stop(db, plan_id, stop_id),
    lambda db, plan_id, stop_id, rep_id: restore_stop(db, plan_id, stop_id),
    lambda db, plan_id, stop_id, rep_id: reoptimize_plan(db, plan_id),
    lambda db, plan_id, stop_id, rep_id: reset_plan(db, plan_id),
    lambda db, plan_id, stop_id, rep_id: approve_plan(db, plan_id),
]


@pytest.mark.parametrize("mutate", MUTATIONS)
def test_mutations_are_rejected_once_a_plan_is_approved(db_session, rep, mutate):
    _make_account(db_session, rep, "Account A")
    plan = open_week(db_session)
    stop_id = _active(plan)[0].id
    approve_plan(db_session, plan.id)

    with pytest.raises(PlanApprovedError):
        mutate(db_session, plan.id, stop_id, rep.id)


@pytest.mark.parametrize("mutate", MUTATIONS)
def test_a_past_weeks_plan_is_read_only(db_session, rep, mutate):
    _make_account(db_session, rep, "Account A")
    plan = open_week(db_session)
    stop_id = _active(plan)[0].id

    with (
        patch.object(manager_control, "_today", return_value=TODAY + timedelta(weeks=1)),
        pytest.raises(PastWeekError),
    ):
        mutate(db_session, plan.id, stop_id, rep.id)


def test_a_past_approved_plan_cannot_be_reopened(db_session, rep):
    _make_account(db_session, rep, "Account A")
    plan = open_week(db_session)
    approve_plan(db_session, plan.id)

    with (
        patch.object(manager_control, "_today", return_value=TODAY + timedelta(weeks=1)),
        pytest.raises(PastWeekError),
    ):
        reopen_plan(db_session, plan.id)


# --- What the Routes page receives ----------------------------------------


def test_serialize_plan_groups_stops_with_distances_due_dates_and_totals(db_session, rep):
    _make_account(db_session, rep, "Account A", lat=HOME_BASE_LAT + 0.01)
    _make_account(db_session, rep, "Account B", lat=HOME_BASE_LAT + 0.02)
    plan = open_week(db_session)

    body = serialize_plan(db_session, plan)

    assert body["week_start"] == WEEK_START.isoformat()
    assert body["week_end"] == (WEEK_START + timedelta(days=6)).isoformat()
    assert body["status"] == "draft"
    assert body["is_current"] is True
    assert body["is_past"] is False
    assert body["editable"] is True
    stops = body["routes"]["Test Rep"]
    assert [s["account_name"] for s in stops] == ["Account A", "Account B"]
    assert all(s["distance_from_previous_miles"] > 0 for s in stops)
    assert stops[0]["due_date"] == (TODAY - timedelta(days=30) + timedelta(days=14)).isoformat()
    assert "Overdue" in stops[0]["reason"]
    assert stops[0]["avg_sale_per_stop"] == 130.0
    # Without OSRM, distances are straight-line and there's no road path.
    assert body["route_geometry"] == {"Test Rep": None}
    rep_totals = body["totals"]["by_rep"]["Test Rep"]
    assert rep_totals["stops"] == 2
    assert rep_totals["miles"] == pytest.approx(sum(s["distance_from_previous_miles"] for s in stops), abs=0.2)
    assert rep_totals["est_revenue"] == 260.0
    assert body["totals"]["overall"] == rep_totals


def test_serialize_plan_reports_what_changed_and_removed_stops(db_session, rep):
    _make_account(db_session, rep, "Account A", lat=HOME_BASE_LAT + 0.01)
    _make_account(db_session, rep, "Account B", lat=HOME_BASE_LAT + 0.02)
    account_c = _make_account(db_session, rep, "Account C", lat=HOME_BASE_LAT + 0.03)
    extra = _make_account(db_session, rep, "Extra", lat=HOME_BASE_LAT + 0.05, days_ago=2)
    plan = open_week(db_session)
    body = serialize_plan(db_session, plan)
    assert body["changes"] == {"added": 0, "removed": 0, "moved": 0}

    _, stop_b, stop_c = _active(plan)
    remove_stop(db_session, plan.id, stop_c.id)
    update_stop(db_session, plan.id, stop_b.id, position=1)
    add_stop(db_session, plan.id, rep.id, extra.id)
    body = serialize_plan(db_session, plan)

    # One stop was moved (B ahead of A); A only shifted because of it.
    assert body["changes"] == {"added": 1, "removed": 1, "moved": 1}
    assert [s["account_id"] for s in body["removed_stops"]] == [account_c.id]
    assert next(s for s in body["routes"]["Test Rep"] if s["account_id"] == extra.id)["manually_added"] is True


def test_serialize_plan_flags_visited_no_longer_due_and_newly_due(db_session, rep):
    visited = _make_account(db_session, rep, "Visited", lat=HOME_BASE_LAT + 0.01)
    repinned = _make_account(db_session, rep, "Repinned", lat=HOME_BASE_LAT + 0.02)
    plan = open_week(db_session)

    # Since the plan was made: one stop got visited, one account was
    # pinned to a longer interval, and a brand-new account appeared.
    db_session.add(Visit(account=visited, rep=rep, visit_date=WEEK_START + timedelta(days=1), sale_amount=150.0))
    repinned.override_interval_days = 60
    new_account = _make_account(db_session, rep, "Brand New", lat=HOME_BASE_LAT + 0.03, days_ago=None)
    db_session.commit()

    body = serialize_plan(db_session, plan)

    stops = {s["account_name"]: s for s in body["routes"]["Test Rep"]}
    assert stops["Visited"]["visited_this_week"] is True
    assert stops["Visited"]["no_longer_due"] is False
    assert stops["Repinned"]["visited_this_week"] is False
    assert stops["Repinned"]["no_longer_due"] is True
    assert [a["account_id"] for a in body["newly_due"]] == [new_account.id]
    assert body["newly_due"][0]["rep_name"] == "Test Rep"


def test_serialize_plan_does_not_list_a_removed_stop_as_newly_due(db_session, rep):
    _make_account(db_session, rep, "Account A")
    plan = open_week(db_session)
    remove_stop(db_session, plan.id, _active(plan)[0].id)

    assert serialize_plan(db_session, plan)["newly_due"] == []


def test_serialize_plan_marks_approved_and_past_plans_not_editable(db_session, rep):
    _make_account(db_session, rep, "Account A")
    plan = open_week(db_session)
    approve_plan(db_session, plan.id)
    assert serialize_plan(db_session, plan)["editable"] is False

    reopen_plan(db_session, plan.id)
    with patch.object(manager_control, "_today", return_value=TODAY + timedelta(weeks=1)):
        body = serialize_plan(db_session, plan)
    assert body["editable"] is False
    assert body["is_past"] is True
    assert body["newly_due"] == []


def test_serialize_plan_uses_osrm_road_distances_and_geometry_when_available(db_session, rep):
    _make_account(db_session, rep, "Account A", lat=HOME_BASE_LAT + 0.01)
    _make_account(db_session, rep, "Account B", lat=HOME_BASE_LAT + 0.02)
    plan = open_week(db_session)
    road = {"geometry": [(28.0, -82.1), (28.01, -82.1), (28.02, -82.1)], "leg_miles": [1.5, 2.25]}

    with (
        patch("app.services.manager_control.is_osrm_available", return_value=True),
        patch("app.services.manager_control.get_route_with_legs", return_value=road),
    ):
        body = serialize_plan(db_session, plan)

    assert [s["distance_from_previous_miles"] for s in body["routes"]["Test Rep"]] == [1.5, 2.2]
    assert body["route_geometry"]["Test Rep"] == [[28.0, -82.1], [28.01, -82.1], [28.02, -82.1]]
    assert body["totals"]["by_rep"]["Test Rep"]["miles"] == 3.8


# --- Daily routes ----------------------------------------------------------
# Drivers work from a daily route, so a rep's week is stored and returned
# as day trips. Twelve due accounts on the default schedule (10 stops a
# day, Monday-Friday) need two days, Monday and Tuesday; how many land on
# each is up to the route engine, so the tests read it from the plan.

MONDAY, TUESDAY, WEDNESDAY, FRIDAY = (WEEK_START + timedelta(days=n) for n in (0, 1, 2, 4))


def _two_day_plan(db, rep):
    for i in range(12):
        _make_account(db, rep, f"Account {i:02d}", lat=HOME_BASE_LAT + 0.01 * (i + 1))
    return open_week(db)


def _by_day(plan):
    days: dict[date, list] = {}
    for stop in _active(plan):
        days.setdefault(stop.day_date, []).append(stop)
    return days


def test_open_week_gives_every_stop_a_day_and_numbers_the_week_day_by_day(db_session, rep):
    plan = _two_day_plan(db_session, rep)

    days = _by_day(plan)
    assert list(days) == [MONDAY, TUESDAY]
    assert sum(len(stops) for stops in days.values()) == 12
    assert max(len(stops) for stops in days.values()) <= 10
    # stop_order runs through Monday before Tuesday starts.
    assert [s.day_date for s in _active(plan)] == [MONDAY] * len(days[MONDAY]) + [TUESDAY] * len(days[TUESDAY])


def test_a_day_marked_off_after_the_plan_was_made_is_flagged(db_session, rep):
    """S-3.10 assumes days off come before the plan; one marked later
    leaves stops on that day, so the plan says so."""
    plan = _two_day_plan(db_session, rep)
    set_day_off(db_session, rep.id, TUESDAY, off=True)

    monday, tuesday = serialize_plan(db_session, plan)["days_by_rep"]["Test Rep"]

    assert (monday["rep_day_off"], tuesday["rep_day_off"]) == (False, True)


def test_a_stop_moved_onto_its_stores_blocked_day_is_flagged(db_session, rep):
    """S-3.11: generated plans keep restrictions; a manager's move can
    break one, and the plan says which and why."""
    plan = _two_day_plan(db_session, rep)
    stop = _by_day(plan)[MONDAY][0]
    stop.account.blocked_weekdays = [TUESDAY.weekday()]
    db_session.commit()
    update_stop(db_session, plan.id, stop.id, day_date=TUESDAY)

    moved = next(s for s in serialize_plan(db_session, plan)["routes"]["Test Rep"] if s["stop_id"] == stop.id)

    assert moved["restriction_broken"] == "Store doesn't take visits on Tuesdays"
    assert moved["arrival_time"].endswith(("am", "pm"))


def test_serialize_plan_returns_each_day_with_its_own_numbering_and_totals(db_session, rep):
    plan = _two_day_plan(db_session, rep)
    on_monday, on_tuesday = (len(stops) for stops in _by_day(plan).values())

    body = serialize_plan(db_session, plan)

    stops = body["routes"]["Test Rep"]
    assert [s["day_label"] for s in stops] == ["Mon Aug 31"] * on_monday + ["Tue Sep 1"] * on_tuesday
    assert [s["day_stop_order"] for s in stops] == [*range(1, on_monday + 1), *range(1, on_tuesday + 1)]
    assert [s["day"] for s in stops] == [1] * on_monday + [2] * on_tuesday

    monday, tuesday = body["days_by_rep"]["Test Rep"]
    assert (monday["day_date"], monday["stops"]) == (MONDAY.isoformat(), on_monday)
    assert (tuesday["day_date"], tuesday["stops"]) == (TUESDAY.isoformat(), on_tuesday)
    assert monday["usual_max_stops"] == 10
    assert monday["is_usual_work_day"] is True
    # Every day starts from Keel Farms, so Tuesday's first leg is measured
    # from home rather than from Monday's last stop.
    first_tuesday = stops[on_monday]
    assert first_tuesday["distance_from_previous_miles"] == pytest.approx(
        haversine_miles(HOME_BASE_LAT, HOME_BASE_LON, first_tuesday["latitude"], first_tuesday["longitude"]),
        abs=0.05,
    )
    totals = body["totals"]["by_rep"]["Test Rep"]
    assert totals["miles"] == pytest.approx(monday["miles"] + tuesday["miles"], abs=0.11)
    assert totals["stops"] == 12


def test_suggest_week_is_grouped_by_day_the_same_way(db_session, rep):
    for i in range(12):
        _make_account(db_session, rep, f"Account {i:02d}", lat=HOME_BASE_LAT + 0.01 * (i + 1))

    suggestion = suggest_week(db_session)

    monday, tuesday = suggestion["days_by_rep"]["Test Rep"]
    assert (monday["day_label"], tuesday["day_label"]) == ("Mon Aug 31", "Tue Sep 1")
    assert monday["stops"] + tuesday["stops"] == 12
    stops = suggestion["routes"]["Test Rep"]
    assert [s["day_stop_order"] for s in stops] == [*range(1, monday["stops"] + 1), *range(1, tuesday["stops"] + 1)]


def test_moving_a_stop_to_another_day_puts_it_at_the_end_of_that_day(db_session, rep):
    plan = _two_day_plan(db_session, rep)
    on_monday, on_tuesday = (len(stops) for stops in _by_day(plan).values())
    moved = _by_day(plan)[MONDAY][0]

    plan = update_stop(db_session, plan.id, moved.id, day_date=TUESDAY)

    days = _by_day(plan)
    assert [len(days[MONDAY]), len(days[TUESDAY])] == [on_monday - 1, on_tuesday + 1]
    assert days[TUESDAY][-1].id == moved.id
    assert [s.stop_order for s in _active(plan)] == list(range(1, 13))


def test_a_stop_can_be_moved_to_a_day_with_no_stops_yet(db_session, rep):
    plan = _two_day_plan(db_session, rep)
    moved = _by_day(plan)[MONDAY][0]

    plan = update_stop(db_session, plan.id, moved.id, day_date=FRIDAY)

    assert [s.id for s in _by_day(plan)[FRIDAY]] == [moved.id]
    labels = [d["day_label"] for d in serialize_plan(db_session, plan)["days_by_rep"]["Test Rep"]]
    assert labels == ["Mon Aug 31", "Tue Sep 1", "Fri Sep 4"]


def test_a_stop_cannot_be_moved_outside_the_week_of_its_plan(db_session, rep):
    plan = _two_day_plan(db_session, rep)
    stop = _active(plan)[0]

    with pytest.raises(ValueError, match="outside this plan's week"):
        update_stop(db_session, plan.id, stop.id, day_date=WEEK_START + timedelta(days=7))


def test_moving_a_stop_up_or_down_within_a_day_keeps_its_day(db_session, rep):
    plan = _two_day_plan(db_session, rep)
    tuesday_before = _by_day(plan)[TUESDAY]
    first, second = tuesday_before[:2]

    # Positions count through the whole week, so the first stop on
    # Tuesday sits right after the last one on Monday.
    plan = update_stop(db_session, plan.id, second.id, position=first.stop_order)

    tuesday = _by_day(plan)[TUESDAY]
    assert [tuesday[0].id, tuesday[1].id] == [second.id, first.id]
    assert len(tuesday) == len(tuesday_before)


def test_an_added_stop_goes_on_the_chosen_day(db_session, rep):
    plan = _two_day_plan(db_session, rep)
    on_tuesday = len(_by_day(plan)[TUESDAY])
    extra = _make_account(db_session, rep, "Extra", lat=HOME_BASE_LAT + 0.2, days_ago=2)

    plan = add_stop(db_session, plan.id, rep.id, extra.id, day_date=TUESDAY)

    tuesday = _by_day(plan)[TUESDAY]
    assert tuesday[-1].account_id == extra.id
    assert len(tuesday) == on_tuesday + 1


def test_an_added_stop_defaults_to_the_lightest_remaining_work_day(db_session, rep):
    plan = _two_day_plan(db_session, rep)
    extra = _make_account(db_session, rep, "Extra", lat=HOME_BASE_LAT + 0.2, days_ago=2)

    plan = add_stop(db_session, plan.id, rep.id, extra.id)

    # Today is Thursday: Monday-Wednesday are gone, Thursday is empty.
    added = next(s for s in _active(plan) if s.account_id == extra.id)
    assert added.day_date == TODAY


def test_a_restored_stop_returns_to_the_day_it_was_on(db_session, rep):
    plan = _two_day_plan(db_session, rep)
    monday_before = _by_day(plan)[MONDAY]
    stop = monday_before[0]
    remove_stop(db_session, plan.id, stop.id)

    plan = restore_stop(db_session, plan.id, stop.id)

    monday = _by_day(plan)[MONDAY]
    assert monday[-1].id == stop.id
    assert len(monday) == len(monday_before)


def test_reoptimize_reorders_within_each_day_and_never_moves_a_stop_to_another_day(db_session, rep):
    plan = _two_day_plan(db_session, rep)
    before = {s.id: s.day_date for s in _active(plan)}
    # Scramble Tuesday so there is something to re-order.
    tuesday = _by_day(plan)[TUESDAY]
    update_stop(db_session, plan.id, tuesday[-1].id, position=tuesday[0].stop_order)

    plan = reoptimize_plan(db_session, plan.id)

    assert {s.id: s.day_date for s in _active(plan)} == before
    assert [s.stop_order for s in _active(plan)] == list(range(1, 13))


def test_moving_one_stop_counts_as_one_move_however_many_others_shift(db_session, rep):
    plan = _two_day_plan(db_session, rep)
    monday, tuesday = _by_day(plan).values()

    # To another day: everything after it on Monday shifts up a place.
    update_stop(db_session, plan.id, monday[0].id, day_date=TUESDAY)
    assert serialize_plan(db_session, plan)["changes"]["moved"] == 1

    # And the last stop of a long day to the front of that day.
    update_stop(db_session, plan.id, tuesday[-1].id, position=tuesday[0].stop_order)
    assert serialize_plan(db_session, plan)["changes"]["moved"] == 2

    reset_plan(db_session, plan.id)
    assert serialize_plan(db_session, plan)["changes"]["moved"] == 0

