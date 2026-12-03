"""Fixing an account's map location (S-1.8). An account with no pin is
stored, kept out of route planning and listed with the reason "No location"
until a manager types its address or drops its pin on the map.

Looking an address up uses the importer's own geocoders and cache
(import_mobisoft.GeocodeCache): OpenStreetMap, then the US Census geocoder,
then OpenStreetMap's search for the business by name. Only the typed street
address (and the account's name, for the last step) is sent. A lookup saves
nothing; the manager confirms the pin, moving it if need be, and saves.
A location a manager saves is marked LocationSource.MANAGER, so later
imports leave its address alone (import_mobisoft, import_route_snapshot,
rebuild_local).
"""

from datetime import datetime, timezone

import httpx
from sqlalchemy import select

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db import import_mobisoft
from app.db.import_mobisoft import (
    GEOCODE_CACHE_CSV,
    GeocodeCache,
    address_queries,
    build_pinata_address_book,
    parse_store_key,
)
from app.db.models import Account, LocationSource
from app.services.account_management import AccountNotFoundError, _serialize
from app.services.distance import haversine_miles
from app.services.grading import grade_all_accounts
from app.services.routing import SERVICE_RADIUS_MILES

STATE = "FL"
# A generous box around Florida: catches swapped or mistyped coordinates
# (a pin in the Gulf or in Georgia) without second-guessing a real one.
FLORIDA_LAT = (24.3, 31.1)
FLORIDA_LON = (-87.7, -79.8)


class LocationOutOfBoundsError(ValueError):
    pass


def _distance(latitude: float, longitude: float) -> dict:
    miles = haversine_miles(HOME_BASE_LAT, HOME_BASE_LON, latitude, longitude)
    return {"miles_from_keel_farms": round(miles, 1), "outside_service_area": miles > SERVICE_RADIUS_MILES}


def _why_no_location(account: Account, pinata_book: dict[tuple[str, int], str]) -> str:
    if account.street_address:
        return "Its address couldn't be placed on the map -- check it, or drop the pin by hand."
    # The importer also tries the store's Piñata address, which it doesn't
    # keep on the account: one there means the geocoders couldn't place it.
    pinata_address = pinata_book.get(parse_store_key(account.name))
    if pinata_address:
        return (
            f"Its address from Piñata ({pinata_address}) couldn't be placed on the map -- "
            "check it, or drop the pin by hand."
        )
    if account.quickbooks_name:
        return "QuickBooks has no street address for it."
    return "No address on file: it isn't matched to a QuickBooks customer."


def accounts_needing_location(db) -> list[dict]:
    """Active accounts with no map pin, with what's known of their address."""
    accounts = db.execute(
        select(Account).where(Account.is_active, Account.latitude.is_(None)).order_by(Account.name)
    ).scalars()
    pinata_book = build_pinata_address_book(import_mobisoft.PINATA_CSV)
    return [
        {
            "account_id": a.id,
            "account_name": a.name,
            "city": a.city,
            "street_address": a.street_address,
            "zip_code": a.zip_code,
            "rep_name": a.rep.name,
            "reason": _why_no_location(a, pinata_book),
        }
        for a in accounts
    ]


def locate_address(
    street: str,
    city: str,
    zip_code: str | None,
    business_name: str | None = None,
    client: httpx.Client | None = None,
    cache: GeocodeCache | None = None,
) -> dict | None:
    """Where an address is, or None if no geocoder places it (or none is
    reachable): the importer's geocoders, most specific address first, then
    the business by name in its city. Nothing is saved to the account."""
    street, city, zip_code = street.strip(), city.strip(), (zip_code or "").strip()
    if not street or not city:
        return None
    cache = cache or GeocodeCache(GEOCODE_CACHE_CSV)
    own_client = client is None
    client = client or httpx.Client()
    try:
        found = None
        for query in address_queries(street, city, STATE, zip_code):
            found = cache.geocode(query, client)
            if found:
                break
        if not found and business_name:
            found = cache.geocode_business(business_name, street, city, STATE, zip_code, client)
    finally:
        if own_client:
            client.close()
    try:
        cache.save()
    except OSError:
        pass  # a read-only server: the lookup still worked, it just isn't remembered
    if not found:
        return None
    latitude, longitude = found
    return {"latitude": latitude, "longitude": longitude, **_distance(latitude, longitude)}


def set_location(
    db,
    account_id: int,
    street: str | None,
    city: str,
    zip_code: str | None,
    latitude: float,
    longitude: float,
) -> dict:
    """Save the address and pin a manager confirmed. Imports keep it."""
    account = db.get(Account, account_id)
    if account is None:
        raise AccountNotFoundError(f"No account with id {account_id}")
    if not (FLORIDA_LAT[0] <= latitude <= FLORIDA_LAT[1] and FLORIDA_LON[0] <= longitude <= FLORIDA_LON[1]):
        raise LocationOutOfBoundsError(
            f"{latitude:.4f}, {longitude:.4f} isn't in Florida -- check the pin (latitude first, then longitude)"
        )
    account.street_address = (street or "").strip() or None
    account.city = city.strip() or account.city
    account.zip_code = (zip_code or "").strip() or None
    account.latitude, account.longitude = latitude, longitude
    account.location_source = LocationSource.MANAGER
    db.commit()
    db.refresh(account)

    grade_by_id = grade_all_accounts(db, datetime.now(tz=timezone.utc).date())
    return {**_serialize(account, grade_by_id), **_distance(latitude, longitude)}
