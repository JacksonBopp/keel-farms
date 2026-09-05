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


def test_flags_chronic_zero_sale_account(db_session):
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
    assert results[0]["recommendation"] == "review"
    assert results[0]["avg_sale_per_stop"] == 0.0
    assert results[0]["avg_dwell_minutes"] == 10.0
    # Needed by the map view -- coordinates weren't in this response at
    # all until added for that; regression-guard the contract explicitly.
    assert results[0]["latitude"] == 28.0
    assert results[0]["longitude"] == -82.1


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


def test_rejects_non_positive_lookback_days(db_session):
    with pytest.raises(ValueError):
        recommend_daily_assignments(db_session, lookback_days=0)
