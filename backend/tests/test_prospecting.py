from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import Account, AccountType, Prospect, Rep, RepRole, Visit
from app.services.prospecting import score_prospects

TODAY = date(2026, 9, 3)


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _make_high_performing_account(db, rep, name, lat, lon, account_type=AccountType.LIQUOR_STORE):
    account = Account(
        name=name,
        account_type=account_type,
        city="Plant City",
        latitude=lat,
        longitude=lon,
        rep=rep,
    )
    db.add(account)
    db.flush()
    # First visited ~5 months ago with no order: past the first 60 days (a new
    # account is graded TBD) and with a full grading window.
    db.add(Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=149), sale_amount=0.0))
    for weeks_ago in (1, 2, 3):
        db.add(
            Visit(
                account=account,
                rep=rep,
                visit_date=TODAY - timedelta(weeks=weeks_ago),
                sale_amount=1000.0,  # ~$600/month over the grading window: grade A
                dwell_minutes=30,
            )
        )
    db.commit()
    return account


def test_prospect_near_two_high_performers_is_high_potential(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()

    _make_high_performing_account(db_session, rep, "Strong Store A", 28.00, -82.10)
    _make_high_performing_account(db_session, rep, "Strong Store B", 28.01, -82.11)

    prospect = Prospect(
        name="Candidate Liquor Store",
        account_type=AccountType.LIQUOR_STORE,
        city="Plant City",
        latitude=28.005,
        longitude=-82.105,
    )
    db_session.add(prospect)
    db_session.commit()

    results = score_prospects(db_session, as_of=TODAY)

    assert len(results) == 1
    assert results[0]["tier"] == "high_potential"
    assert results[0]["nearby_high_performer_count"] == 2
    # Needed by the map view -- coordinates weren't in this response at
    # all until added for that; regression-guard the contract explicitly.
    assert results[0]["latitude"] == 28.005
    assert results[0]["longitude"] == -82.105


def test_prospect_far_from_everything_is_low_signal(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()

    _make_high_performing_account(db_session, rep, "Strong Store A", 28.00, -82.10)

    # ~1 degree away is roughly 60-70 miles -- well outside the 10mi signal radius.
    prospect = Prospect(
        name="Faraway Candidate",
        account_type=AccountType.LIQUOR_STORE,
        city="Somewhere Else",
        latitude=29.0,
        longitude=-83.0,
    )
    db_session.add(prospect)
    db_session.commit()

    results = score_prospects(db_session, as_of=TODAY)

    assert results[0]["tier"] == "low_signal"
    assert results[0]["nearby_high_performer_count"] == 0


def test_nearby_high_performer_of_different_type_does_not_count(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()

    _make_high_performing_account(
        db_session, rep, "Strong Restaurant", 28.00, -82.10, account_type=AccountType.RESTAURANT
    )

    prospect = Prospect(
        name="Candidate Liquor Store",
        account_type=AccountType.LIQUOR_STORE,
        city="Plant City",
        latitude=28.001,
        longitude=-82.101,
    )
    db_session.add(prospect)
    db_session.commit()

    results = score_prospects(db_session, as_of=TODAY)

    assert results[0]["nearby_high_performer_count"] == 0
    assert results[0]["tier"] == "low_signal"


def test_nearest_existing_stop_distance_is_computed(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    account = Account(
        name="Existing Account",
        account_type=AccountType.GROCERY,
        city="Plant City",
        latitude=28.0186,
        longitude=-82.1201,
        rep=rep,
    )
    db_session.add_all([rep, account])
    db_session.flush()
    db_session.add(
        Visit(account=account, rep=rep, visit_date=TODAY, sale_amount=50.0, dwell_minutes=15)
    )

    prospect = Prospect(
        name="Nearby Candidate",
        account_type=AccountType.LIQUOR_STORE,
        city="Plant City",
        latitude=28.0186,
        longitude=-82.1201,
    )
    db_session.add(prospect)
    db_session.commit()

    results = score_prospects(db_session, as_of=TODAY)

    assert results[0]["nearest_existing_stop_miles"] == 0.0


def test_store_of_a_chain_keel_farms_is_already_in_is_high_potential(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    for number in ("0101", "0102"):
        db_session.add(
            Account(
                name=f"Publix #{number}",
                account_type=AccountType.GROCERY,
                city="Tampa",
                latitude=27.95,
                longitude=-82.45,
                rep=rep,
            )
        )
    db_session.add(
        Prospect(
            name="Publix Super Markets Inc #0777",
            account_type=AccountType.GROCERY,
            city="Lakeland",
            latitude=28.04,
            longitude=-81.95,
        )
    )
    db_session.add(
        Prospect(
            name="Aldi #41",
            account_type=AccountType.GROCERY,
            city="Plant City",
            latitude=28.02,
            longitude=-82.12,
        )
    )
    db_session.commit()

    results = {r["name"]: r for r in score_prospects(db_session, as_of=TODAY)}

    publix = results["Publix Super Markets Inc #0777"]
    assert publix["tier"] == "high_potential"
    assert publix["chain"] == "Publix"
    assert "already in 2 other Publix stores" in publix["reason"]
    aldi = results["Aldi #41"]
    assert aldi["tier"] == "low_signal"
    assert "buyer" in aldi["reason"]


def test_next_step_hands_off_to_the_rep_already_nearby():
    from app.services.prospecting import next_step

    nearby = (28.0, -82.0, AccountType.BAR, "Bottles Pub", "Carlos")
    step = next_step(AccountType.BAR, None, 0, 0.4, nearby)
    assert step.startswith("Carlos already stops at Bottles Pub, 0.4 mi away")
    assert "bar manager" in step

    far = next_step(AccountType.RESTAURANT, None, 0, 12.0, nearby)
    assert far.startswith("Call first")


def test_next_step_for_chains():
    from app.services.prospecting import next_step

    in_chain = next_step(AccountType.GROCERY, "publix", 152, 9.0, None)
    assert "152 other Publix stores" in in_chain
    new_chain = next_step(AccountType.GROCERY, "aldi", 0, 1.0, None)
    assert "Aldi's regional or corporate buyer" in new_chain
