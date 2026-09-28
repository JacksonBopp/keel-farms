from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import Account, AccountType, Rep, RepRole, Visit
from app.services.recommendation import recommend_daily_assignments

TODAY = date(2026, 9, 3)


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def test_flags_review_when_most_but_not_all_recent_stops_sold_zero(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    account = Account(
        name="Mostly Zero Sale Store",
        account_type=AccountType.LIQUOR_STORE,
        city="Plant City",
        latitude=28.0,
        longitude=-82.1,
        rep=rep,
    )
    db_session.add_all([rep, account])
    db_session.flush()

    # 2 of 3 stops sold zero (67% >= the 40% chronic-zero rate), but the
    # most recent one sold something -- distinct from full zero, which is
    # "on_demand" instead (see the test below).
    for weeks_ago, sale in ((3, 0.0), (2, 0.0), (1, 150.0)):
        db_session.add(
            Visit(
                account=account,
                rep=rep,
                visit_date=TODAY - timedelta(weeks=weeks_ago),
                sale_amount=sale,
                dwell_minutes=10,
            )
        )
    db_session.commit()

    results = recommend_daily_assignments(db_session, as_of=TODAY)

    assert len(results) == 1
    assert results[0]["recommendation"] == "review"
    assert results[0]["avg_sale_per_stop"] == 50.0
    assert results[0]["avg_dwell_minutes"] == 10.0
    # Needed by the map view -- coordinates weren't in this response at
    # all until added for that; regression-guard the contract explicitly.
    assert results[0]["latitude"] == 28.0
    assert results[0]["longitude"] == -82.1
    # "review" accounts are deprioritized to a 30-day interval rather than
    # dropped outright -- see VISIT_INTERVAL_DAYS's docstring.
    assert results[0]["recommended_visit_interval_days"] == 30
    assert results[0]["next_visit_due"] == (TODAY - timedelta(weeks=1) + timedelta(days=30)).isoformat()


def test_recommends_on_demand_when_every_recent_visit_sold_zero(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    account = Account(
        name="Zero Sale Store",
        account_type=AccountType.LIQUOR_STORE,
        city="Plant City",
        latitude=28.0,
        longitude=-82.1,
        rep=rep,
    )
    db_session.add_all([rep, account])
    db_session.flush()

    for weeks_ago in (1, 2, 3):
        db_session.add(
            Visit(
                account=account,
                rep=rep,
                visit_date=TODAY - timedelta(weeks=weeks_ago),
                sale_amount=0.0,
                dwell_minutes=10,
            )
        )
    db_session.commit()

    results = recommend_daily_assignments(db_session, as_of=TODAY)

    assert len(results) == 1
    assert results[0]["recommendation"] == "on_demand"
    assert results[0]["avg_sale_per_stop"] == 0.0
    # No standing schedule for on_demand accounts -- see VISIT_INTERVAL_DAYS's
    # docstring. routing.py relies on this to never auto-route them.
    assert results[0]["recommended_visit_interval_days"] is None
    assert results[0]["next_visit_due"] is None


def test_flags_high_performer_for_increased_frequency(db_session):
    rep = Rep(name="Test Rep", role=RepRole.SALES_UPSELL, hire_date=date(2020, 1, 1))
    account = Account(
        name="Big Spender Restaurant",
        account_type=AccountType.RESTAURANT,
        city="Lakeland",
        latitude=28.0,
        longitude=-82.0,
        rep=rep,
    )
    db_session.add_all([rep, account])
    db_session.flush()

    for weeks_ago in (1, 2, 3):
        db_session.add(
            Visit(
                account=account,
                rep=rep,
                visit_date=TODAY - timedelta(weeks=weeks_ago),
                sale_amount=200.0,
                dwell_minutes=40,
            )
        )
    db_session.commit()

    results = recommend_daily_assignments(db_session, as_of=TODAY)

    assert len(results) == 1
    assert results[0]["recommendation"] == "increase_frequency"
    # High performers get a shorter (7-day) recommended interval.
    assert results[0]["recommended_visit_interval_days"] == 7
    assert results[0]["next_visit_due"] == (TODAY - timedelta(weeks=1) + timedelta(days=7)).isoformat()


def test_accounts_with_no_recent_visits_are_excluded(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    account = Account(
        name="Stale Account",
        account_type=AccountType.GROCERY,
        city="Tampa",
        latitude=27.9,
        longitude=-82.4,
        rep=rep,
    )
    db_session.add_all([rep, account])
    db_session.flush()

    db_session.add(
        Visit(
            account=account,
            rep=rep,
            visit_date=TODAY - timedelta(days=200),
            sale_amount=150.0,
            dwell_minutes=20,
        )
    )
    db_session.commit()

    results = recommend_daily_assignments(db_session, as_of=TODAY)

    assert results == []


def test_avg_dwell_minutes_is_averaged_not_last_value(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    account = Account(
        name="Varying Dwell Account",
        account_type=AccountType.RESTAURANT,
        city="Brandon",
        latitude=27.9,
        longitude=-82.3,
        rep=rep,
    )
    db_session.add_all([rep, account])
    db_session.flush()

    for weeks_ago, dwell in ((1, 10), (2, 20), (3, 30)):
        db_session.add(
            Visit(
                account=account,
                rep=rep,
                visit_date=TODAY - timedelta(weeks=weeks_ago),
                sale_amount=100.0,
                dwell_minutes=dwell,
            )
        )
    db_session.commit()

    results = recommend_daily_assignments(db_session, as_of=TODAY)

    assert results[0]["avg_dwell_minutes"] == 20.0


def test_lookback_days_narrows_the_window(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    account = Account(
        name="Mixed History Account",
        account_type=AccountType.BAR,
        city="Brandon",
        latitude=27.9,
        longitude=-82.3,
        rep=rep,
    )
    db_session.add_all([rep, account])
    db_session.flush()

    # One recent $200 visit (5 days ago) and one old $0 visit (60 days
    # ago). A 90-day window sees both (lower average); a 30-day window
    # should only see the recent one.
    db_session.add(
        Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=5), sale_amount=200.0, dwell_minutes=30)
    )
    db_session.add(
        Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=60), sale_amount=0.0, dwell_minutes=10)
    )
    db_session.commit()

    wide_window = recommend_daily_assignments(db_session, as_of=TODAY, lookback_days=90)
    narrow_window = recommend_daily_assignments(db_session, as_of=TODAY, lookback_days=30)

    assert wide_window[0]["visits_in_window"] == 2
    assert wide_window[0]["avg_sale_per_stop"] == 100.0
    assert narrow_window[0]["visits_in_window"] == 1
    assert narrow_window[0]["avg_sale_per_stop"] == 200.0


def test_next_visit_due_is_based_on_the_most_recent_visit(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    account = Account(
        name="Multi Visit Account",
        account_type=AccountType.LIQUOR_STORE,
        city="Plant City",
        latitude=28.0,
        longitude=-82.1,
        rep=rep,
    )
    db_session.add_all([rep, account])
    db_session.flush()

    # Visits at 3, 10, and 20 days ago -- the most recent (3 days ago)
    # should anchor next_visit_due, not the oldest or an average.
    for days_ago, sale in ((3, 130.0), (10, 130.0), (20, 130.0)):
        db_session.add(
            Visit(
                account=account,
                rep=rep,
                visit_date=TODAY - timedelta(days=days_ago),
                sale_amount=sale,
                dwell_minutes=15,
            )
        )
    db_session.commit()

    results = recommend_daily_assignments(db_session, as_of=TODAY)

    assert results[0]["recommendation"] == "maintain"
    assert results[0]["recommended_visit_interval_days"] == 14
    assert results[0]["next_visit_due"] == (TODAY - timedelta(days=3) + timedelta(days=14)).isoformat()


def test_rejects_non_positive_lookback_days(db_session):
    with pytest.raises(ValueError):
        recommend_daily_assignments(db_session, lookback_days=0)


def test_override_interval_wins_over_computed_recommendation(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    account = Account(
        name="Manager Pinned Account",
        account_type=AccountType.RESTAURANT,
        city="Lakeland",
        latitude=28.0,
        longitude=-82.0,
        rep=rep,
        override_interval_days=21,
    )
    db_session.add_all([rep, account])
    db_session.flush()

    # Would otherwise be "maintain" (14-day interval) on the computed
    # numbers alone -- the manager's 21-day pin should win instead.
    for weeks_ago in (1, 2, 3):
        db_session.add(
            Visit(
                account=account,
                rep=rep,
                visit_date=TODAY - timedelta(weeks=weeks_ago),
                sale_amount=130.0,
                dwell_minutes=15,
            )
        )
    db_session.commit()

    results = recommend_daily_assignments(db_session, as_of=TODAY)

    assert results[0]["recommendation"] == "maintain"
    assert results[0]["recommended_visit_interval_days"] == 21
    assert results[0]["effective_interval_days"] == 21
    assert results[0]["override_interval_days"] == 21
    assert results[0]["override_weekday_enforced"] is False


def test_override_interval_gives_on_demand_account_a_standing_schedule(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    account = Account(
        name="Pinned On Demand Account",
        account_type=AccountType.LIQUOR_STORE,
        city="Plant City",
        latitude=28.0,
        longitude=-82.1,
        rep=rep,
        override_interval_days=45,
    )
    db_session.add_all([rep, account])
    db_session.flush()

    # Every recent stop sold zero -- would normally be "on_demand" with no
    # standing schedule at all. A manager's override should still give it
    # one, since pinning an interval is a deliberate decision to do so.
    for weeks_ago in (1, 2, 3):
        db_session.add(
            Visit(
                account=account,
                rep=rep,
                visit_date=TODAY - timedelta(weeks=weeks_ago),
                sale_amount=0.0,
                dwell_minutes=10,
            )
        )
    db_session.commit()

    results = recommend_daily_assignments(db_session, as_of=TODAY)

    assert results[0]["recommendation"] == "on_demand"
    assert results[0]["recommended_visit_interval_days"] == 45
    assert results[0]["next_visit_due"] is not None


def test_override_weekday_is_returned_but_not_enforced(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    account = Account(
        name="Weekday Pinned Account",
        account_type=AccountType.BAR,
        city="Plant City",
        latitude=28.0,
        longitude=-82.1,
        rep=rep,
        override_weekday=2,
    )
    db_session.add_all([rep, account])
    db_session.flush()
    db_session.add(
        Visit(account=account, rep=rep, visit_date=TODAY - timedelta(weeks=1), sale_amount=130.0, dwell_minutes=15)
    )
    db_session.commit()

    results = recommend_daily_assignments(db_session, as_of=TODAY)

    assert results[0]["override_weekday"] == 2
    assert results[0]["override_weekday_enforced"] is False
    # No override_interval_days set -- the computed interval still applies.
    assert results[0]["recommended_visit_interval_days"] == 14
