"""SRS S-1.8: an account with no map location is stored, kept off routes and
listed with the reason "No location" -- and a manager can fix it in the app,
by typing its address (looked up with the importer's geocoders) or dropping
the pin, without a later import undoing it."""

import csv
from datetime import date
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db import import_mobisoft, rebuild_local
from app.db.base import Base, get_db
from app.db.import_mobisoft import GeocodeCache, address_queries
from app.db.models import Account, AccountType, LocationSource, Rep, RepRole
from app.main import app
from app.services import manager_control
from app.services.account_location import (
    LocationOutOfBoundsError,
    accounts_needing_location,
    locate_address,
    set_location,
)
from app.services.manager_control import open_week, reset_plan, serialize_plan
from app.services.routing import SERVICE_RADIUS_MILES

TODAY = date(2026, 9, 3)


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


@pytest.fixture(autouse=True)
def _no_waiting():
    # The geocoders pause between requests to respect their usage rules.
    with patch.object(import_mobisoft.time, "sleep"):
        yield


def _rep(db):
    rep = Rep(name="Rep One", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db.add(rep)
    db.flush()
    return rep


def _unplaced(db, rep, name="Unplaced", street=None, quickbooks_name=None):
    account = Account(
        name=name,
        account_type=AccountType.BAR,
        city="Plant City",
        street_address=street,
        zip_code="33563" if street else None,
        quickbooks_name=quickbooks_name,
        rep=rep,
    )
    db.add(account)
    db.commit()
    return account


def _cache(tmp_path, rows):
    path = tmp_path / "geocode_cache.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([["query", "lat", "lon"], *rows])
    return GeocodeCache(path)


def _offline_client(seen):
    def handler(request):
        seen.append(str(request.url))
        raise httpx.ConnectError("offline", request=request)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_accounts_with_no_pin_are_listed_with_why(db_session):
    rep = _rep(db_session)
    _unplaced(db_session, rep, "No match")
    _unplaced(db_session, rep, "No street", quickbooks_name="No street")
    _unplaced(db_session, rep, "Not found", street="1 Nowhere Rd", quickbooks_name="Not found")
    inactive = _unplaced(db_session, rep, "Inactive")
    inactive.is_active = False
    db_session.add(Account(name="Placed", account_type=AccountType.BAR, city="Dover", latitude=28.0, longitude=-82.2, rep=rep))
    db_session.commit()

    listed = {a["account_name"]: a["reason"] for a in accounts_needing_location(db_session)}

    assert listed == {
        "No match": "No address on file: it isn't matched to a QuickBooks customer.",
        "No street": "QuickBooks has no street address for it.",
        "Not found": "Its address couldn't be placed on the map -- check it, or drop the pin by hand.",
    }


def test_an_address_the_geocoder_could_not_place_is_not_called_no_address(tmp_path, monkeypatch, db_session):
    # TC-1.8.1: the importer tried a Piñata address for an account matched to
    # no QuickBooks customer, and no geocoder placed it. The account is
    # listed as before, but its reason must not say it has no address.
    address = "9999 Imaginary Nowhere Rd, Atlantis Shoals, FL 39999, USA"
    pinata = tmp_path / "pinata.csv"
    pinata.write_text(
        "LOCATION_NAME,ADDRESS\n"
        f'Publix #9901,"{address}"\n'
        'Publix #9903,"7 Elm St, Dover, FL 33527, USA"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(import_mobisoft, "PINATA_CSV", pinata)
    rep = _rep(db_session)
    _unplaced(db_session, rep, "Publix #9901")
    _unplaced(db_session, rep, "Publix #9902")
    _unplaced(db_session, rep, "Publix #9903", quickbooks_name="Publix #9903")

    listed = {a["account_name"]: a["reason"] for a in accounts_needing_location(db_session)}

    assert listed == {
        "Publix #9901": f"Its address from Piñata ({address}) couldn't be placed on the map -- check it, "
        "or drop the pin by hand.",
        "Publix #9902": "No address on file: it isn't matched to a QuickBooks customer.",
        "Publix #9903": "Its address from Piñata (7 Elm St, Dover, FL 33527, USA) couldn't be placed on the map "
        "-- check it, or drop the pin by hand.",
    }


def test_looking_up_an_address_uses_the_importer_geocoders_and_saves_nothing(tmp_path, db_session):
    query = address_queries("12 Oak St", "Dover", "FL", "33527")[0]
    cache = _cache(tmp_path, [[query, "27.99", "-82.22"]])
    seen = []

    found = locate_address("12 Oak St", "Dover", "33527", "A Store", client=_offline_client(seen), cache=cache)

    assert (found["latitude"], found["longitude"]) == (27.99, -82.22)
    assert found["outside_service_area"] is False and 0 < found["miles_from_keel_farms"] < 10
    assert seen == []  # answered from the cache


def test_an_address_no_geocoder_places_is_not_found(tmp_path):
    queries = address_queries("1 Nowhere Rd", "Dover", "FL", "33527")
    misses = [[q, "", ""] for q in queries] + [["census|" + q, "", ""] for q in queries]
    misses.append(["osmname|A Store, Dover, FL|1 Nowhere Rd|33527", "", ""])
    seen = []

    found = locate_address(
        "1 Nowhere Rd", "Dover", "33527", "A Store", client=_offline_client(seen), cache=_cache(tmp_path, misses)
    )

    assert found is None and seen == []


def test_with_the_geocoders_unreachable_it_is_not_found_and_nothing_is_remembered(tmp_path):
    seen = []
    cache = _cache(tmp_path, [])

    assert locate_address("12 Oak St", "Dover", "33527", "A Store", client=_offline_client(seen), cache=cache) is None
    assert seen  # it did try
    # A network failure isn't evidence the address is bad, so it isn't cached as a miss.
    assert GeocodeCache(tmp_path / "geocode_cache.csv")._cache == {}


def test_saving_a_location_marks_it_set_by_a_manager_and_reports_the_distance(db_session):
    account = _unplaced(db_session, _rep(db_session))

    saved = set_location(db_session, account.id, " 12 Oak St ", "Dover", "33527", 27.99, -82.22)

    assert (saved["street_address"], saved["city"], saved["zip_code"]) == ("12 Oak St", "Dover", "33527")
    assert (saved["latitude"], saved["longitude"], saved["location_source"]) == (27.99, -82.22, "manager")
    assert saved["outside_service_area"] is False
    assert accounts_needing_location(db_session) == []

    far = set_location(db_session, account.id, None, "Gainesville", None, 29.65, -82.32)
    assert far["outside_service_area"] is True and far["miles_from_keel_farms"] > SERVICE_RADIUS_MILES


@pytest.mark.parametrize(("lat", "lon"), [(-82.22, 27.99), (40.71, -74.0), (27.0, -90.0)])
def test_a_pin_outside_florida_is_refused(db_session, lat, lon):
    account = _unplaced(db_session, _rep(db_session))

    with pytest.raises(LocationOutOfBoundsError):
        set_location(db_session, account.id, None, "Dover", None, lat, lon)
    db_session.refresh(account)
    assert account.latitude is None


@pytest.mark.usefixtures("grade_on_as_of")
def test_an_unplaced_account_is_listed_as_no_location_then_routed_once_placed(db_session):
    # TC-1.8.1 / AC-1.8.1
    account = _unplaced(db_session, _rep(db_session), street="1 Nowhere Rd")
    with (
        patch.object(manager_control, "_today", return_value=TODAY),
        patch("app.services.routing.is_osrm_available", return_value=False),
        patch("app.services.manager_control.is_osrm_available", return_value=False),
    ):
        plan = open_week(db_session)
        shown = serialize_plan(db_session, plan)
        assert shown["routes"] == {}
        assert [(u["account_id"], u["reason_label"]) for u in shown["unscheduled"]] == [(account.id, "No location")]

        set_location(db_session, account.id, "12 Oak St", "Plant City", "33563", HOME_BASE_LAT + 0.01, HOME_BASE_LON)
        shown = serialize_plan(db_session, reset_plan(db_session, plan.id))

    assert [s["account_id"] for s in shown["routes"]["Rep One"]] == [account.id]
    assert shown["unscheduled"] == []


def test_a_rebuild_keeps_a_location_a_manager_set(monkeypatch, engine):
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(rebuild_local, "SessionLocal", sessions)
    db = sessions()
    rep = _rep(db)
    db.add_all(
        [
            Account(
                name="Fixed by hand", account_type=AccountType.BAR, city="Dover", street_address="12 Oak St",
                zip_code="33527", latitude=27.99, longitude=-82.22, location_source=LocationSource.MANAGER, rep=rep,
            ),
            Account(
                name="Geocoded", account_type=AccountType.BAR, city="Tampa", latitude=27.95, longitude=-82.45,
                location_source=LocationSource.GEOCODED, rep=rep,
            ),
        ]
    )
    db.commit()

    saved = rebuild_local.save_overrides()
    assert [s["name"] for s in saved] == ["Fixed by hand"]
    # The rebuild re-imports it with the QuickBooks address, or none.
    db.query(Account).filter_by(name="Fixed by hand").update(
        {Account.street_address: None, Account.latitude: None, Account.longitude: None, Account.location_source: None}
    )
    db.commit()

    assert rebuild_local.restore_overrides(saved) == []
    fixed = db.query(Account).filter_by(name="Fixed by hand").one()
    assert (fixed.street_address, fixed.latitude, fixed.location_source) == ("12 Oak St", 27.99, LocationSource.MANAGER)
    db.close()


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


def test_the_location_endpoints(client, db_session):
    account = _unplaced(db_session, _rep(db_session), street="1 Nowhere Rd")
    account_id = account.id

    assert [a["account_name"] for a in client.get("/api/accounts/needs-location").json()] == ["Unplaced"]

    with patch("app.api.routes.accounts.locate_address", return_value=None):
        lookup = client.post(f"/api/accounts/{account_id}/locate", json={"street_address": "1 Nowhere Rd", "city": "Dover"})
    assert lookup.json() == {"found": False}
    with patch(
        "app.api.routes.accounts.locate_address",
        return_value={"latitude": 27.99, "longitude": -82.22, "miles_from_keel_farms": 7.0, "outside_service_area": False},
    ):
        lookup = client.post(f"/api/accounts/{account_id}/locate", json={"street_address": "12 Oak St", "city": "Dover"})
    assert lookup.json()["found"] is True and lookup.json()["latitude"] == 27.99
    assert client.post("/api/accounts/999/locate", json={"street_address": "x", "city": "y"}).status_code == 404

    bad = client.patch(f"/api/accounts/{account_id}/location", json={"city": "Dover", "latitude": 40.7, "longitude": -74.0})
    assert bad.status_code == 422
    good = client.patch(
        f"/api/accounts/{account_id}/location",
        json={"street_address": "12 Oak St", "city": "Dover", "zip_code": "33527", "latitude": 27.99, "longitude": -82.22},
    )
    assert good.status_code == 200 and good.json()["location_source"] == "manager"
    assert client.get("/api/accounts/needs-location").json() == []
