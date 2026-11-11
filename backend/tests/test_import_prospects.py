import httpx
import pytest

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.import_prospects import (
    NEAR_ROUTE_MILES,
    PROSPECT_RADIUS_MILES,
    SERVICE_RADIUS_MILES,
    CustomerIndex,
    License,
    address_key,
    census_batch,
    classify,
    display_name,
    within_reach,
)
from app.db.models import AccountType
from app.services.distance import haversine_miles

MILES_PER_DEGREE_LAT = haversine_miles(0, 0, 1, 0)


def _north_of_home(miles: float) -> tuple[float, float]:
    return (HOME_BASE_LAT + miles / MILES_PER_DEGREE_LAT, HOME_BASE_LON)


def _east_of(point: tuple[float, float], miles: float) -> tuple[float, float]:
    lat, lon = point
    return (lat, lon + miles / haversine_miles(lat, 0, lat, 1))


def _license(name, series="2APS", modifier="", street="100 Main St", zip_code="33563"):
    return License(
        number="BEV0000001",
        series=series,
        modifier=modifier,
        name=name,
        street=street,
        city="PLANT CITY",
        zip_code=zip_code,
    )


def test_classify_package_licenses():
    assert classify(_license("PUBLIX SUPER MARKETS, INC. #2107")) == AccountType.GROCERY
    assert classify(_license("WAL MART SUPERCENTER #1245")) == AccountType.GROCERY
    assert classify(_license("HAPPY LIQUOR", series="3PS")) == AccountType.LIQUOR_STORE
    assert classify(_license("NEIGHBORHOOD WINE SHOP")) == AccountType.LIQUOR_STORE


def test_classify_leaves_out_convenience_gas_and_pharmacy():
    for name in ("7-ELEVEN STORE #38336A", "CIRCLE K #2709", "CVS/PHARMACY #3606", "DOLLAR GENERAL #31162"):
        assert classify(_license(name)) is None
    assert classify(_license("WALGREENS #15519", series="3PS")) is None


def test_classify_on_premises_licenses():
    assert classify(_license("LOST KANGAROO PUB", series="4COP")) == AccountType.BAR
    assert classify(_license("DUNEDIN BREWERY", series="2COP")) == AccountType.BAR
    assert classify(_license("OSTERIA BRICCO", series="4COP", modifier="SFS")) == AccountType.RESTAURANT
    assert classify(_license("SARIONE RESTAURANT", series="2COP")) == AccountType.RESTAURANT
    assert classify(_license("COURTYARD BY MARRIOTT", series="4COP")) == AccountType.OTHER
    assert classify(_license("WINE LIBRARY DADE CITY", series="2COP")) == AccountType.LIQUOR_STORE
    assert classify(_license("FUMA SMOKE SHOP AND HOOKAH LOUNGE", series="4COP")) is None


def test_address_key_ignores_suffixes_suites_and_directions():
    assert address_key("4651 Cortez Road W, Ste 3", "34210-1234") == "4651 cortez|342"
    # QuickBooks sometimes has the mailing ZIP instead of the store's.
    assert address_key("4651 W CORTEZ RD", "34201") == "4651 cortez|342"
    assert address_key("P O Box 12", "34210") is None


def test_customer_index_matches_by_address_or_name_in_same_zip():
    customers = CustomerIndex(
        [
            ("Total Wine #0901", "4625 Millenia Plaza Way", "Orlando", "32839"),
            ("Beef O'Brady's", "", "Plant City", "33563"),
            ("Publix #0834", "", "", "33601"),
        ]
    )
    # Same chain store number, whatever the ZIP or spelling.
    assert customers.is_customer(_license("PUBLIX SUPER MARKETS INC #834", street="16560 N NEBRASKA AVE", zip_code="33549"))
    assert not customers.is_customer(_license("PUBLIX SUPER MARKETS INC #835", street="1 Elsewhere", zip_code="33549"))
    # Same address, different spelling of the name.
    assert customers.is_customer(_license("TOTAL WINE & MORE #901", street="4625 MILLENIA PLAZA WAY", zip_code="32839"))
    # Same name in the same ZIP.
    assert customers.is_customer(_license("BEEF O BRADYS", street="9 Other Rd", zip_code="33563"))
    # Same chain somewhere else is still a prospect.
    lic = _license("BEEF O BRADYS", street="9 Other Rd", zip_code="33510")
    lic.city = "BRANDON"
    assert not customers.is_customer(lic)


def test_display_name_title_cases_without_breaking_apostrophes():
    assert display_name("BEEF O'BRADY'S #123") == "Beef O'Brady's #123"


def test_census_batch_parses_matches_and_skips_misses():
    body = (
        '"0","100 MAIN ST, PLANT CITY, FL, 33563","Match","Exact","100 MAIN ST, PLANT CITY, FL, 33563",'
        '"-82.1,28.0","1","L"\n'
        '"1","9 NOWHERE, PLANT CITY, FL, 33563","No_Match"\n'
    )
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, text=body)))

    found = census_batch([_license("A"), _license("B")], client)

    assert found == {"0": (28.0, -82.1)}


def test_same_spot_same_name_is_an_existing_customer_but_a_chain_next_door_is_not():
    from app.db.import_prospects import same_spot_account

    accounts = [(27.8600, -82.2100, "kennys", "Kennys Liquors Lithia")]

    assert same_spot_account("KENNYS LIQUOR", (27.8601, -82.2100), accounts) == "Kennys Liquors Lithia"
    # Same spot, different business.
    assert same_spot_account("LITHIA TAVERN", (27.8601, -82.2100), accounts) is None
    # Same name, but a mile away: a different location.
    assert same_spot_account("KENNYS LIQUOR", (27.8750, -82.2100), accounts) is None
    # Chains are matched by store number instead.
    assert same_spot_account("WINN DIXIE LIQUOR 2476", (27.8601, -82.2100), [(27.86, -82.21, "winn", "Winn Dixie")]) is None


def test_the_prospect_distances_are_the_policy_values():
    # 50 mi, plus out to the 80-mile service radius when near an A/B account.
    assert (PROSPECT_RADIUS_MILES, SERVICE_RADIUS_MILES, NEAR_ROUTE_MILES) == (50, 80, 5)


def test_a_prospect_inside_the_prospect_radius_is_kept_without_any_account_nearby():
    assert within_reach(_north_of_home(PROSPECT_RADIUS_MILES - 1), [])


@pytest.mark.parametrize(
    ("account_miles_away", "kept"),
    [(NEAR_ROUTE_MILES - 1, True), (NEAR_ROUTE_MILES + 1, False)],
)
def test_beyond_the_prospect_radius_it_is_kept_only_near_an_a_or_b_account(account_miles_away, kept):
    prospect = _north_of_home((PROSPECT_RADIUS_MILES + SERVICE_RADIUS_MILES) / 2)
    assert within_reach(prospect, []) is False
    assert within_reach(prospect, [_east_of(prospect, account_miles_away)]) is kept


def test_beyond_the_service_radius_it_is_left_out_even_next_to_an_a_or_b_account():
    prospect = _north_of_home(SERVICE_RADIUS_MILES + 1)
    assert within_reach(prospect, [_east_of(prospect, 0.5)]) is False

