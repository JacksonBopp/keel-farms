"""SRS S-3.3: each account belongs to one rep, and a manager can change it in
the app -- including every account of a rep who has left, which is listed
with a suggested new owner until assigned."""

from datetime import date, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.base import Base, get_db
from app.db.models import Account, AccountType, Rep, RepRole, Visit
from app.main import app
from app.services import manager_control
from app.services.account_management import (
    AccountNotFoundError,
    InactiveRepError,
    RepNotFoundError,
    accounts_needing_rep,
    create_account,
    reassign_accounts,
    set_account_rep,
)
from app.services.distance import haversine_miles
from app.services.manager_control import open_week, reset_plan, serialize_plan
from app.services.reps import list_reps, update_rep

TODAY = date(2026, 9, 3)
MILES_PER_DEGREE_LAT = haversine_miles(0, 0, 1, 0)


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


def _rep(db, name, active=True):
    rep = Rep(name=name, role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1), is_active=active)
    db.add(rep)
    db.flush()
    return rep


def _account(db, rep, name, city="Plant City", miles_north=None, visits_by=()):
    account = Account(
        name=name,
        account_type=AccountType.LIQUOR_STORE,
        city=city,
        latitude=None if miles_north is None else HOME_BASE_LAT + miles_north / MILES_PER_DEGREE_LAT,
        longitude=None if miles_north is None else HOME_BASE_LON,
        rep=rep,
    )
    db.add(account)
    db.flush()
    for i, visitor in enumerate(visits_by):
        db.add(Visit(account=account, rep=visitor, visit_date=TODAY - timedelta(days=10 + i), sale_amount=100.0))
    db.commit()
    return account


def _needing(db):
    return {n["account_name"]: n for n in accounts_needing_rep(db)}


def test_an_account_whose_rep_left_is_suggested_to_the_active_rep_who_visited_it_most(db_session):
    former, ana, ben = _rep(db_session, "Former", active=False), _rep(db_session, "Ana"), _rep(db_session, "Ben")
    _account(db_session, former, "Shared store", visits_by=[former, former, former, ben, ben, ana])

    entry = _needing(db_session)["Shared store"]

    # The former rep's own visits don't count; Ben visited it twice, Ana once.
    assert (entry["rep_name"], entry["suggested_rep_name"], entry["suggestion_reason"]) == (
        "Former",
        "Ben",
        "Visited it 2 times.",
    )


def test_otherwise_the_rep_with_most_accounts_in_its_city_then_the_nearest_account(db_session):
    former, ana, ben = _rep(db_session, "Former", active=False), _rep(db_session, "Ana"), _rep(db_session, "Ben")
    _account(db_session, ana, "Ana in Dover", city="Dover", miles_north=30)
    _account(db_session, ben, "Ben in Dover 1", city="Dover", miles_north=31)
    _account(db_session, ben, "Ben in Dover 2", city="Dover", miles_north=32)
    _account(db_session, ana, "Ana in Lakeland", city="Lakeland", miles_north=10)
    _account(db_session, former, "Former in Dover", city="Dover", miles_north=40)
    _account(db_session, former, "Former, Unknown city", city="Unknown", miles_north=12)
    _account(db_session, former, "Former, nothing to go on", city="Unknown")

    needing = _needing(db_session)

    assert needing["Former in Dover"]["suggested_rep_name"] == "Ben"
    assert needing["Former in Dover"]["suggestion_reason"] == "Has 2 accounts in Dover."
    assert needing["Former, Unknown city"]["suggested_rep_name"] == "Ana"
    assert needing["Former, Unknown city"]["suggestion_reason"] == "Has the closest account, 2 mi away."
    assert needing["Former, nothing to go on"]["suggested_rep_id"] is None
    # Accounts of active reps, and inactive accounts, aren't listed.
    assert set(needing) == {"Former in Dover", "Former, Unknown city", "Former, nothing to go on"}


def test_an_account_can_only_be_given_to_an_active_rep(db_session):
    former, ana = _rep(db_session, "Former", active=False), _rep(db_session, "Ana")
    account = _account(db_session, ana, "Store")

    with pytest.raises(InactiveRepError):
        set_account_rep(db_session, account.id, former.id)
    with pytest.raises(RepNotFoundError):
        set_account_rep(db_session, account.id, 999)
    with pytest.raises(AccountNotFoundError):
        set_account_rep(db_session, 999, ana.id)

    ben = _rep(db_session, "Ben")
    assert set_account_rep(db_session, account.id, ben.id)["rep_name"] == "Ben"


def test_a_new_account_cannot_be_created_for_a_rep_who_has_left(db_session):
    former = _rep(db_session, "Former", active=False)

    with pytest.raises(InactiveRepError):
        create_account(db_session, "New store", AccountType.BAR, "Dover", former.id)


def test_assigning_several_accounts_is_all_or_nothing_and_empties_the_list(db_session):
    former, ana = _rep(db_session, "Former", active=False), _rep(db_session, "Ana")
    first = _account(db_session, former, "First")
    second = _account(db_session, former, "Second")

    with pytest.raises(InactiveRepError):
        reassign_accounts(db_session, [(first.id, ana.id), (second.id, former.id)])
    db_session.expire_all()
    assert first.rep_id == former.id  # nothing changed

    reassign_accounts(db_session, [(first.id, ana.id), (second.id, ana.id)])
    assert accounts_needing_rep(db_session) == []


def test_the_reps_screen_counts_a_rep_s_active_accounts_and_marking_one_left_keeps_them(db_session):
    ana = _rep(db_session, "Ana")
    _account(db_session, ana, "One")
    inactive = _account(db_session, ana, "Two")
    inactive.is_active = False
    db_session.commit()

    update_rep(db_session, ana.id, {"is_active": False})

    assert {r["name"]: r["active_accounts"] for r in list_reps(db_session)} == {"Ana": 1}
    assert [n["account_name"] for n in accounts_needing_rep(db_session)] == ["One"]


@pytest.mark.usefixtures("grade_on_as_of")
def test_a_reassigned_account_is_routed_under_its_new_rep_after_a_reset(db_session):
    former, ana = _rep(db_session, "Former", active=False), _rep(db_session, "Ana")
    account = _account(db_session, former, "Store", miles_north=3)
    with (
        patch.object(manager_control, "_today", return_value=TODAY),
        patch("app.services.routing.is_osrm_available", return_value=False),
        patch("app.services.manager_control.is_osrm_available", return_value=False),
    ):
        plan = open_week(db_session)
        assert [u["reason"] for u in serialize_plan(db_session, plan)["unscheduled"]] == ["rep_inactive"]

        set_account_rep(db_session, account.id, ana.id)
        listed = serialize_plan(db_session, plan)["unscheduled"]
        assert listed[0]["detail"].endswith("Now assigned to Ana -- reset the plan to route it.")

        shown = serialize_plan(db_session, reset_plan(db_session, plan.id))
        assert [s["account_id"] for s in shown["routes"]["Ana"]] == [account.id]
        assert shown["unscheduled"] == []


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


def test_the_api_assigns_owners_and_lists_accounts_needing_one(client, db_session):
    former, ana = _rep(db_session, "Former", active=False), _rep(db_session, "Ana")
    first = _account(db_session, former, "First", visits_by=[ana])
    second = _account(db_session, former, "Second")
    ids = {"first": first.id, "second": second.id, "former": former.id, "ana": ana.id}

    listed = client.get("/api/accounts/needs-rep").json()
    assert [(n["account_name"], n["suggested_rep_name"]) for n in listed] == [("First", "Ana"), ("Second", None)]

    refused = client.patch(f"/api/accounts/{ids['first']}/rep", json={"rep_id": ids["former"]})
    assert refused.status_code == 422
    assert client.patch(f"/api/accounts/{ids['first']}/rep", json={"rep_id": ids["ana"]}).json()["rep_name"] == "Ana"

    bad_batch = client.post(
        "/api/accounts/reassign", json={"assignments": [{"account_id": ids["second"], "rep_id": ids["former"]}]}
    )
    assert bad_batch.status_code == 422
    assert client.post("/api/accounts/reassign", json={"assignments": []}).status_code == 422
    done = client.post(
        "/api/accounts/reassign", json={"assignments": [{"account_id": ids["second"], "rep_id": ids["ana"]}]}
    )
    assert [a["rep_name"] for a in done.json()] == ["Ana"]
    assert client.get("/api/accounts/needs-rep").json() == []
