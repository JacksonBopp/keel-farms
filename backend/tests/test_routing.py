from datetime import date, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.base import Base
from app.db.models import Account, AccountType, Rep, RepRole, Visit
from app.services.distance import haversine_miles
from app.services.grading import POLICY as GRADING_POLICY
from app.services.reps import set_day_off
from app.services.routing import generate_routes

TODAY = date(2026, 9, 3)


@pytest.fixture(autouse=True)
def _force_haversine_fallback():
    # These tests are about due-date/ordering logic, not the OSRM
    # integration itself (that's covered in test_distance.py) -- forcing
    # the fallback path keeps them deterministic regardless of whether
    # real OSRM happens to be running on whatever machine runs the suite.
    with patch("app.services.routing.is_osrm_available", return_value=False):
        yield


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

    stops = routes["Test Rep"]["stops"]
    assert len(stops) == 1
    assert stops[0]["days_since_last_visit"] is None
    assert "Never visited" in stops[0]["reason"]
    # No OSRM in this test (forced fallback), so no route geometry.
    assert routes["Test Rep"]["route_geometry"] is None


def test_recently_visited_maintain_account_is_not_due(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    account = _make_account(db_session, rep, "Recently Visited", HOME_BASE_LAT, HOME_BASE_LON)
    # 3 visits at $130 (~$79/month -> grade C, 30-day cadence), most
    # recent only 5 days ago -- should NOT be due yet.
    _add_visits(db_session, account, rep, [5, 12, 19], 130.0)

    routes = generate_routes(db_session, as_of=TODAY)

    assert routes == {}


def test_planned_visits_count_as_visits_for_future_weeks(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    account = _make_account(db_session, rep, "Stale Account", HOME_BASE_LAT, HOME_BASE_LON)
    # $1,200 over 5 months is grade B, a "maintain" 14-day interval; last
    # really visited 20 days ago -- due on its own, but a planned visit
    # 3 days ago pushes it out of the window.
    _add_visits(db_session, account, rep, [20, 27, 34], 400.0)

    planned = TODAY - timedelta(days=3)
    assert generate_routes(db_session, as_of=TODAY, planned_visits={account.id: planned}) == {}

    # Planning further ahead, it comes due again 14 days after the planned visit.
    routes = generate_routes(db_session, as_of=TODAY + timedelta(days=12), planned_visits={account.id: planned})
    stop = routes["Test Rep"]["stops"][0]
    assert stop["due_date"] == (planned + timedelta(days=14)).isoformat()
    assert "Planned for the week of" in stop["reason"]


def test_a_planned_never_visited_account_comes_due_on_the_new_account_interval(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    account = _make_account(db_session, rep, "New Account", HOME_BASE_LAT, HOME_BASE_LON)
    db_session.commit()
    planned = TODAY - timedelta(days=3)
    no_order_interval = GRADING_POLICY.new_interval_no_order

    # Planned, but no visit has come in yet: not due again right away...
    assert generate_routes(db_session, as_of=TODAY, planned_visits={account.id: planned}) == {}

    # ...but once the new-account interval for no order has passed.
    as_of = planned + timedelta(days=no_order_interval)
    stop = generate_routes(db_session, as_of=as_of, planned_visits={account.id: planned})["Test Rep"]["stops"][0]
    assert stop["due_date"] == as_of.isoformat()
    assert stop["effective_interval_days"] == no_order_interval
    assert f"due again every {no_order_interval} days" in stop["reason"]


def test_suggested_stops_include_their_due_date(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    account = _make_account(db_session, rep, "Stale Account", HOME_BASE_LAT, HOME_BASE_LON)
    # $1,200 over 5 months is grade B, a 14-day interval.
    _add_visits(db_session, account, rep, [20, 27, 34], 400.0)

    stop = generate_routes(db_session, as_of=TODAY)["Test Rep"]["stops"][0]

    assert stop["due_date"] == (TODAY - timedelta(days=20) + timedelta(days=14)).isoformat()


def test_stale_maintain_account_is_due(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    account = _make_account(db_session, rep, "Stale Account", HOME_BASE_LAT, HOME_BASE_LON)
    # $1,200 over 5 months (~$243/month) is grade B, a 14-day cadence; the
    # most recent visit was 20 days ago -- should be due.
    _add_visits(db_session, account, rep, [20, 27, 34], 400.0)

    routes = generate_routes(db_session, as_of=TODAY)

    assert len(routes["Test Rep"]["stops"]) == 1
    assert routes["Test Rep"]["stops"][0]["days_since_last_visit"] == 20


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

    stops = routes["Test Rep"]["stops"]
    assert [s["account_name"] for s in stops] == ["Near Account", "Far Account"]
    assert stops[0]["stop_order"] == 1
    assert stops[1]["stop_order"] == 2


def test_rejects_non_positive_planning_days(db_session):
    with pytest.raises(ValueError):
        generate_routes(db_session, planning_days=0)


def test_on_demand_account_is_skipped_without_an_override(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    account = _make_account(db_session, rep, "Zero Sale Store", HOME_BASE_LAT, HOME_BASE_LON)
    # Every recent visit sold zero -- "on_demand", no standing schedule.
    _add_visits(db_session, account, rep, [7, 14, 21], 0.0)

    routes = generate_routes(db_session, as_of=TODAY)

    assert routes == {}


def test_override_interval_puts_an_on_demand_account_back_on_the_route(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    account = _make_account(db_session, rep, "Zero Sale Store", HOME_BASE_LAT, HOME_BASE_LON)
    account.override_interval_days = 10
    # Every recent visit sold zero, but the manager pinned a 10-day
    # interval anyway -- last visit was 21 days ago, well past due.
    _add_visits(db_session, account, rep, [7, 14, 21], 0.0)

    routes = generate_routes(db_session, as_of=TODAY)

    stops = routes["Test Rep"]["stops"]
    assert len(stops) == 1
    assert stops[0]["effective_interval_days"] == 10


def test_uses_batched_osrm_distances_when_available(db_session):
    # Regression test: an earlier version called a per-pair OSRM /route
    # request inside this O(n^2) sort, which meant a real multi-stop
    # route took minutes once OSRM was actually reachable instead of
    # falling back. Verifies the batched /table call is used instead --
    # one call per remaining-stops iteration, not one per pair -- and
    # that the mocked distances are actually respected for ordering.
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    _make_account(db_session, rep, "Far Account", HOME_BASE_LAT + 0.15, HOME_BASE_LON)
    _make_account(db_session, rep, "Near Account", HOME_BASE_LAT + 0.015, HOME_BASE_LON)
    db_session.commit()

    with (
        patch("app.services.routing.is_osrm_available", return_value=True),
        patch("app.services.routing.get_travel_distances_miles_batch") as mock_batch,
        patch("app.services.routing.get_route_geometry", return_value=None) as mock_geometry,
    ):
        # First call: distances from home base to [Far, Near] (insertion
        # order) or [Near, Far] -- respond so "Near" always wins regardless
        # of which account landed first in the unordered `remaining` list.
        def fake_batch(_lat, _lon, destinations, client=None):
            return [
                5.0 if lat == HOME_BASE_LAT + 0.015 else 50.0 for lat, _lon2 in destinations
            ]

        mock_batch.side_effect = fake_batch

        routes = generate_routes(db_session, as_of=TODAY)

    stops = routes["Test Rep"]["stops"]
    assert [s["account_name"] for s in stops] == ["Near Account", "Far Account"]
    assert stops[0]["distance_from_previous_miles"] == 5.0
    # Geometry is fetched once per rep, covering the whole ordered route.
    assert mock_geometry.call_count == 1
    # One batched call per nearest-neighbor iteration (2 stops -> 2 calls),
    # not one per pair (which would be 2 as well here, but the point is
    # it doesn't grow to n^2 -- see the 7-account version below) -- plus
    # one for the day's drive home, checked against the 160-mile limit.
    assert mock_batch.call_count == 3


def test_batched_osrm_calls_dont_grow_quadratically(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    for i in range(7):
        _make_account(db_session, rep, f"Account {i}", HOME_BASE_LAT + i * 0.01, HOME_BASE_LON)
    db_session.commit()

    with (
        patch("app.services.routing.is_osrm_available", return_value=True),
        patch("app.services.routing.get_travel_distances_miles_batch") as mock_batch,
        patch("app.services.routing.get_route_geometry", return_value=None),
    ):
        mock_batch.side_effect = lambda _lat, _lon, destinations, client=None: [1.0] * len(destinations)
        routes = generate_routes(db_session, as_of=TODAY)

    # 7 stops -> 7 iterations -> 7 calls (O(n)). The bug this guards
    # against would have made this 7*6/2 = 21 individual /route calls.
    # Plus one per day for the drive home (S-3.6).
    days = len({s["day_date"] for s in routes["Test Rep"]["stops"]})
    assert mock_batch.call_count == 7 + days


def test_attaches_route_geometry_through_ordered_stops_when_osrm_available(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    _make_account(db_session, rep, "Near Account", HOME_BASE_LAT + 0.015, HOME_BASE_LON)
    db_session.commit()

    fake_geometry = [(HOME_BASE_LAT, HOME_BASE_LON), (HOME_BASE_LAT + 0.015, HOME_BASE_LON)]

    with (
        patch("app.services.routing.is_osrm_available", return_value=True),
        patch(
            "app.services.routing.get_travel_distances_miles_batch",
            return_value=[1.0],
        ),
        patch("app.services.routing.get_route_geometry", return_value=fake_geometry) as mock_geometry,
    ):
        routes = generate_routes(db_session, as_of=TODAY)

    # Requested waypoints are home base first, then each stop in visit
    # order -- not the raw unordered `remaining` list -- and back home at
    # the end of the day.
    (waypoints,), kwargs = mock_geometry.call_args
    assert waypoints == [
        (HOME_BASE_LAT, HOME_BASE_LON),
        (HOME_BASE_LAT + 0.015, HOME_BASE_LON),
        (HOME_BASE_LAT, HOME_BASE_LON),
    ]
    assert "client" in kwargs

    assert routes["Test Rep"]["route_geometry"] == [
        [HOME_BASE_LAT, HOME_BASE_LON],
        [HOME_BASE_LAT + 0.015, HOME_BASE_LON],
    ]


def test_nearest_neighbor_order_accepts_a_custom_start_point():
    from app.services.routing import _nearest_neighbor_order

    # From HOME_BASE, "Near" is closer; starting from a point right next
    # to "Far" instead should flip the ordering.
    stops = [
        {"latitude": HOME_BASE_LAT + 0.15, "longitude": HOME_BASE_LON},  # Far
        {"latitude": HOME_BASE_LAT + 0.015, "longitude": HOME_BASE_LON},  # Near
    ]

    ordered = _nearest_neighbor_order(
        [s.copy() for s in stops],
        use_osrm=False,
        client=None,
        start_lat=HOME_BASE_LAT + 0.16,
        start_lon=HOME_BASE_LON,
    )

    assert ordered[0]["latitude"] == HOME_BASE_LAT + 0.15
    assert ordered[0]["stop_order"] == 1


def test_nearest_neighbor_order_skips_numbering_when_disabled():
    from app.services.routing import _nearest_neighbor_order

    stops = [{"latitude": HOME_BASE_LAT + 0.01, "longitude": HOME_BASE_LON}]
    ordered = _nearest_neighbor_order(stops, use_osrm=False, client=None, number_stops=False)

    assert "stop_order" not in ordered[0]


def test_route_geometry_is_none_when_osrm_available_but_geometry_fetch_fails(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    _make_account(db_session, rep, "Near Account", HOME_BASE_LAT + 0.015, HOME_BASE_LON)
    db_session.commit()

    with (
        patch("app.services.routing.is_osrm_available", return_value=True),
        patch(
            "app.services.routing.get_travel_distances_miles_batch",
            return_value=[1.0],
        ),
        patch("app.services.routing.get_route_geometry", return_value=None),
    ):
        routes = generate_routes(db_session, as_of=TODAY)

    # Distance ordering still works even though the map geometry couldn't
    # be fetched -- geometry is a best-effort visual extra, not required
    # for the route itself to be usable.
    assert len(routes["Test Rep"]["stops"]) == 1
    assert routes["Test Rep"]["route_geometry"] is None


def _new_rep(db):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db.add(rep)
    db.flush()
    return rep


def test_accounts_outside_service_radius_get_no_route_stop(db_session):
    rep = _new_rep(db_session)
    _make_account(db_session, rep, "Nearby", HOME_BASE_LAT + 0.1, HOME_BASE_LON)
    # ~170 miles north (Jacksonville-ish) -- a one-off, not a standing route.
    far = _make_account(db_session, rep, "Far Away", HOME_BASE_LAT + 2.5, HOME_BASE_LON)
    db_session.commit()

    names = [s["account_name"] for s in generate_routes(db_session, as_of=TODAY)["Test Rep"]["stops"]]
    assert names == ["Nearby"]

    # A manager's pinned interval doesn't put it on the route either (S-3.4):
    # it's listed for the manager instead (see test_unscheduled.py).
    far.override_interval_days = 30
    db_session.commit()
    names = [s["account_name"] for s in generate_routes(db_session, as_of=TODAY)["Test Rep"]["stops"]]
    assert names == ["Nearby"]


def test_a_deactivated_account_gets_no_route_stop(db_session):
    rep = _new_rep(db_session)
    _make_account(db_session, rep, "Active Account", HOME_BASE_LAT + 0.1, HOME_BASE_LON)
    inactive = _make_account(db_session, rep, "Closed Store", HOME_BASE_LAT + 0.12, HOME_BASE_LON)
    inactive.is_active = False
    db_session.commit()

    names = [s["account_name"] for s in generate_routes(db_session, as_of=TODAY)["Test Rep"]["stops"]]
    assert names == ["Active Account"]


def test_stops_are_split_into_days_by_direction_from_home(db_session):
    rep = _new_rep(db_session)
    # 10 stops north and 4 south of home: more than one day's worth, so
    # two days -- a north day and a south day, not two even 7-stop days
    # that would send one of them both ways.
    for i in range(10):
        _make_account(db_session, rep, f"North {i}", HOME_BASE_LAT + 0.2 + i * 0.01, HOME_BASE_LON + 0.001 * i)
    for i in range(4):
        _make_account(db_session, rep, f"South {i}", HOME_BASE_LAT - 0.2 - i * 0.01, HOME_BASE_LON + 0.001 * i)
    db_session.commit()

    stops = generate_routes(db_session, as_of=TODAY)["Test Rep"]["stops"]

    days: dict[int, set[str]] = {}
    for stop in stops:
        days.setdefault(stop["day"], set()).add(stop["account_name"].split()[0])
    assert len(days) == 2  # ceil(14 / 12)
    assert all(len(sides) == 1 for sides in days.values())
    assert [s["stop_order"] for s in stops] == list(range(1, 15))
    # Days stay contiguous in stop order.
    assert [s["day"] for s in stops] == sorted(s["day"] for s in stops)


def test_stops_beyond_the_reps_capacity_overflow_instead_of_cramming_days(db_session):
    rep = _new_rep(db_session)
    for i in range(100):
        _make_account(
            db_session,
            rep,
            f"Stop {i}",
            HOME_BASE_LAT + 0.01 * (i % 10),
            HOME_BASE_LON + 0.01 * (i // 10),
        )
    db_session.commit()

    route = generate_routes(db_session, as_of=TODAY, planning_days=7)["Test Rep"]

    # No check-in history -> default Mon-Fri at 10 stops a day.
    assert len(route["stops"]) == 50
    assert len(route["overflow"]) == 50
    assert route["capacity"] == 50
    assert max(s["day"] for s in route["stops"]) == 5
    weekdays = {date.fromisoformat(s["day_date"]).weekday() for s in route["stops"]}
    assert weekdays <= {0, 1, 2, 3, 4}


def test_a_rep_marked_unavailable_gets_no_stops_that_day(db_session):
    """S-3.10 / TC-3.10.1, AC-3.10.1: a day off leaves that rep zero stops
    that day; what no longer fits is listed as over capacity (S-3.7)."""
    rep = _new_rep(db_session)
    for i in range(100):
        _make_account(db_session, rep, f"Stop {i}", HOME_BASE_LAT + 0.01 * (i % 10), HOME_BASE_LON + 0.01 * (i // 10))
    db_session.commit()
    monday = TODAY - timedelta(days=TODAY.weekday())
    tuesday = monday + timedelta(days=1)
    set_day_off(db_session, rep.id, tuesday, off=True)

    route = generate_routes(db_session, as_of=monday, planning_days=7)["Test Rep"]

    assert tuesday.isoformat() not in {s["day_date"] for s in route["stops"]}
    assert route["capacity"] == 40  # four work days of 10, not five
    assert len(route["stops"]) == 40
    assert len(route["overflow"]) == 60


def test_a_rep_off_all_week_gets_no_stops_and_every_due_account_is_listed(db_session):
    rep = _new_rep(db_session)
    for i in range(5):
        _make_account(db_session, rep, f"Stop {i}", HOME_BASE_LAT + 0.01 * i, HOME_BASE_LON)
    db_session.commit()
    monday = TODAY - timedelta(days=TODAY.weekday())
    for offset in range(5):
        set_day_off(db_session, rep.id, monday + timedelta(days=offset), off=True)

    route = generate_routes(db_session, as_of=monday, planning_days=7)["Test Rep"]

    assert route["stops"] == []
    assert len(route["overflow"]) == 5


def test_a_day_off_for_one_rep_leaves_the_others_alone(db_session):
    dana = _new_rep(db_session)
    eli = Rep(name="Eli", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(eli)
    for i in range(30):
        _make_account(db_session, dana if i % 2 else eli, f"Stop {i}", HOME_BASE_LAT + 0.01 * (i % 6), HOME_BASE_LON + 0.01 * (i // 6))
    db_session.commit()
    monday = TODAY - timedelta(days=TODAY.weekday())
    set_day_off(db_session, dana.id, monday, off=True)

    routes = generate_routes(db_session, as_of=monday, planning_days=7)

    assert routes["Test Rep"]["capacity"] == 40
    assert routes["Eli"]["capacity"] == 50


def test_overflow_keeps_grade_a_accounts_on_the_route(db_session):
    rep = _new_rep(db_session)
    # Grade A: ~$600/month. Due weekly, last visited 10 days ago.
    star = _make_account(db_session, rep, "Star Account", HOME_BASE_LAT + 0.3, HOME_BASE_LON)
    _add_visits(db_session, star, rep, [10, 40, 70, 100], 600)
    # 60 never-visited accounts compete for 50 slots.
    for i in range(60):
        _make_account(db_session, rep, f"New {i}", HOME_BASE_LAT + 0.001 * i, HOME_BASE_LON)
    db_session.commit()

    route = generate_routes(db_session, as_of=TODAY, planning_days=7)["Test Rep"]

    assert "Star Account" in {s["account_name"] for s in route["stops"]}
    assert len(route["overflow"]) == len(route["stops"]) + len(route["overflow"]) - route["capacity"]


def test_few_stops_in_opposite_corners_still_become_separate_days(db_session):
    rep = _new_rep(db_session)
    # Two stops ~55mi east (Kissimmee-ish) and two ~55mi southwest
    # (Sarasota-ish): only 4 stops, but no one drives both in a day.
    _make_account(db_session, rep, "East 1", HOME_BASE_LAT + 0.3, HOME_BASE_LON + 0.75)
    _make_account(db_session, rep, "East 2", HOME_BASE_LAT + 0.32, HOME_BASE_LON + 0.78)
    _make_account(db_session, rep, "West 1", HOME_BASE_LAT - 0.7, HOME_BASE_LON - 0.45)
    _make_account(db_session, rep, "West 2", HOME_BASE_LAT - 0.72, HOME_BASE_LON - 0.47)
    db_session.commit()

    stops = generate_routes(db_session, as_of=TODAY)["Test Rep"]["stops"]

    days: dict[int, set[str]] = {}
    for stop in stops:
        days.setdefault(stop["day"], set()).add(stop["account_name"].split()[0])
    assert sorted(map(sorted, days.values())) == [["East"], ["West"]]
