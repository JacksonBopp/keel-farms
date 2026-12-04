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


def _license(name, series="2APS", modifier="", street="1 Example St", zip_code="33563"):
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
    assert classify(_license("WAL MART SUPERCENTER #3911")) == AccountType.GROCERY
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
    assert address_key("8120 Bayview Road W, Ste 3", "34210-1234") == "8120 bayview|342"
    # QuickBooks sometimes has the mailing ZIP instead of the store's.
    assert address_key("8120 W BAYVIEW RD", "34201") == "8120 bayview|342"
    assert address_key("P O Box 12", "34210") is None


def test_customer_index_matches_by_address_or_name_in_same_zip():
    customers = CustomerIndex(
        [
            ("Total Wine #0415", "900 Grand Plaza Way", "Orlando", "32839"),
            ("Fish O'Grady's", "", "Plant City", "33563"),
            ("Publix #0421", "", "", "33601"),
        ]
    )
    # Same chain store number, whatever the ZIP or spelling.
    assert customers.is_customer(_license("PUBLIX SUPER MARKETS INC #421", street="300 N HARBOR AVE", zip_code="33549"))
    assert not customers.is_customer(_license("PUBLIX SUPER MARKETS INC #422", street="1 Elsewhere", zip_code="33549"))
    # Same address, different spelling of the name.
    assert customers.is_customer(_license("TOTAL WINE & MORE #415", street="900 GRAND PLAZA WAY", zip_code="32839"))
    # Same name in the same ZIP.
    assert customers.is_customer(_license("FISH O GRADYS", street="9 Other Rd", zip_code="33563"))
    # Same chain somewhere else is still a prospect.
    lic = _license("FISH O GRADYS", street="9 Other Rd", zip_code="33510")
    lic.city = "BRANDON"
    assert not customers.is_customer(lic)


def test_display_name_title_cases_without_breaking_apostrophes():
    assert display_name("FISH O'GRADY'S #123") == "Fish O'Grady's #123"


def test_census_batch_parses_matches_and_skips_misses():
    body = (
        '"0","1 EXAMPLE ST, PLANT CITY, FL, 33563","Match","Exact","1 EXAMPLE ST, PLANT CITY, FL, 33563",'
        '"-82.1,28.0","1","L"\n'
        '"1","9 NOWHERE, PLANT CITY, FL, 33563","No_Match"\n'
    )
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, text=body)))

    found = census_batch([_license("A"), _license("B")], client)

    assert found == {"0": (28.0, -82.1)}


def test_same_spot_same_name_is_an_existing_customer_but_a_chain_next_door_is_not():
    from app.db.import_prospects import same_spot_account

    accounts = [(27.8600, -82.2100, "harbor", "Harbor Liquors Brandon")]

    assert same_spot_account("HARBOR LIQUOR", (27.8601, -82.2100), accounts) == "Harbor Liquors Brandon"
    # Same spot, different business.
    assert same_spot_account("BRANDON TAVERN", (27.8601, -82.2100), accounts) is None
    # Same name, but a mile away: a different location.
    assert same_spot_account("HARBOR LIQUOR", (27.8750, -82.2100), accounts) is None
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



def _run_command_line_import(tmp_path, monkeypatch, rows, existing=(), miles=None, inactive=()):
    """Runs import_prospects() on a license file of `rows` (number, series,
    DBA, street, ZIP), against an in-memory database already holding
    `existing`. Each address, and its ZIP's centroid, is geocoded 10 miles
    from Keel Farms unless `miles` (by license number) says otherwise;
    licenses in `inactive` are not active. Returns a session on that
    database."""
    import csv

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db import import_prospects as importer
    from app.db.base import Base

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(importer, "SessionLocal", Session)
    with Session() as session:
        session.add_all(existing)
        session.commit()

    miles = miles or {}
    points = {number: _north_of_home(miles.get(number, 10)) for number, *_ in rows}
    license_csv = tmp_path / "bd4006lic.csv"
    with open(license_csv, "w", encoding="latin-1", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            ["License Number", "Series", "Modifier", "DBA", "Owner Name", "Location Address 1",
             "Location Address 2", "Location City", "Location ZIP", "Primary Status"]
        )
        for number, series, dba, street, zip_code in rows:
            status = "99" if number in inactive else "20"
            writer.writerow([number, series, "", dba, "OWNER LLC", street, "", "PLANT CITY", zip_code, status])
    zcta = tmp_path / "zcta.txt"
    zcta.write_text(
        "GEOID\tINTPTLAT\tINTPTLONG\n"
        + "".join(f"{z}\t{points[number][0]}\t{points[number][1]}\n" for number, *_, z in rows),
        encoding="utf-8",
    )
    # Every address already geocoded, so nothing goes out to the Census geocoder.
    cache = tmp_path / "geocoded.csv"
    with open(cache, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["key", "lat", "lon"])
        for number, _, _, street, zip_code in rows:
            writer.writerow([f"{number}|{street}|{zip_code}", *points[number]])
    monkeypatch.setattr(importer, "LICENSE_CSV", license_csv)
    monkeypatch.setattr(importer, "ZCTA_TXT", zcta)
    monkeypatch.setattr(importer, "GEOCODE_CACHE_CSV", cache)
    monkeypatch.setattr(importer, "REVIEW_CSV_OUT", tmp_path / "review.csv")
    monkeypatch.setattr(importer, "QUICKBOOKS_CUSTOMERS_XLS", tmp_path / "no-quickbooks.xls")

    importer.import_prospects()
    return Session()


def test_a_license_number_the_file_repeats_is_stored_once(tmp_path, monkeypatch):
    """AC-1.9.1 / DR-8: a prospect is unique by license number, so a license
    file that repeats one stores it once instead of failing the whole run."""
    from sqlalchemy import select

    from app.db.models import Prospect

    rows = [
        ("BEV0000001", "3PS", "HAPPY HOUR LIQUOR", "10 North Rd", "33801"),
        ("BEV0000002", "2COP", "CORNER PUB", "20 East Rd", "33802"),
        ("BEV0000002", "2COP", "CORNER PUB", "20 East Rd", "33802"),
    ]

    session = _run_command_line_import(tmp_path, monkeypatch, rows)
    stored = sorted(session.execute(select(Prospect.license_number)).scalars())
    session.close()
    assert stored == ["BEV0000001", "BEV0000002"]


def test_a_rerun_replaces_only_its_own_prospects_and_keeps_licenses_a_data_source_stored(tmp_path, monkeypatch):
    """AC-1.9.1 / DR-8: the command-line run replaces the prospects it loaded
    (no source), leaves the ones a dashboard data source stored, and does not
    store again a license one of those already holds -- whether it is kept as
    license_number or, from an older refresh, only as external_ref."""
    from sqlalchemy import select

    from app.db.models import DataSource, DataSourceKind, Prospect

    near = _north_of_home(10)
    florida = DataSource(name="Florida ABT Feed", kind=DataSourceKind.FLORIDA_ABT)

    def prospect(name, **fields):
        return Prospect(
            name=name, account_type=AccountType.BAR, city="Plant City", latitude=near[0], longitude=near[1], **fields
        )

    existing = [
        florida,
        prospect("Old Import", license_number="BEV0000009"),
        prospect("Corner Pub", source=florida, external_ref="BEV0000002", license_number="BEV0000002"),
        prospect("Bayside Tavern", source=florida, external_ref="BEV0000003"),
    ]
    rows = [
        ("BEV0000001", "3PS", "HAPPY HOUR LIQUOR", "10 North Rd", "33801"),
        ("BEV0000002", "2COP", "CORNER PUB", "20 East Rd", "33802"),
        ("BEV0000003", "2COP", "BAYSIDE TAVERN", "30 West Rd", "33803"),
    ]

    session = _run_command_line_import(tmp_path, monkeypatch, rows, existing)
    stored = session.execute(select(Prospect.name, Prospect.source_id.is_not(None))).all()
    session.close()
    assert sorted(stored) == [("Bayside Tavern", True), ("Corner Pub", True), ("Happy Hour Liquor", False)]


def test_reports_how_many_license_rows_it_left_out_and_why(tmp_path, monkeypatch, capsys):
    """TC-1.9.1 inspects the rejection totals: inactive rows, rows outside the
    prospect reach (by ZIP before geocoding, or by address after), and
    repeated license numbers are each counted in the run's summary."""
    rows = [
        ("BEV0000001", "3PS", "HAPPY HOUR LIQUOR", "10 North Rd", "33801"),
        ("BEV0000001", "3PS", "HAPPY HOUR LIQUOR", "10 North Rd", "33801"),
        ("BEV0000002", "2COP", "CORNER PUB", "20 East Rd", "33802"),
        ("BEV0000003", "2COP", "FAR ZIP PUB", "30 North Rd", "32003"),
        ("BEV0000004", "2COP", "LONE PUB", "40 North Rd", "33804"),
        ("BEV0000005", "2APS", "SHELL FOOD MART", "50 North Rd", "33805"),
    ]

    session = _run_command_line_import(
        tmp_path, monkeypatch, rows, miles={"BEV0000003": 200, "BEV0000004": 70}, inactive={"BEV0000002"}
    )
    session.close()

    out = capsys.readouterr().out
    assert "5 active retail licenses of relevant types statewide (1 inactive or other license types left out)" in out
    assert "(1 in ZIP codes beyond the service radius, 1 convenience/gas/pharmacy left out" in out
    assert "1 repeated or already-stored license numbers)" in out
    assert "Loaded 1 prospects (1 outside the radius" in out
