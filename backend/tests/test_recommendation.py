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
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL)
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


def test_flags_high_performer_for_increased_frequency(db_session):
    rep = Rep(name="Test Rep", role=RepRole.SALES_UPSELL)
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
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL)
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
