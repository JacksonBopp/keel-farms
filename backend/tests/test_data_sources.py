from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.base import Base
from app.db.models import Account, AccountType, DataSource, DataSourceKind, Prospect
from app.services.data_sources import refresh_data_source


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _florida_abt_csv_row(**overrides):
    row = {
        "Board": "400",
        "Profession": "4006",
        "Owner Name": "TEST OWNER LLC",
        "Series": "4COP",
        "Modifier": "",
        "DBA": "Test Restaurant",
        "Location Address 1": "123 Main St",
        "Location Address 2": "",
        "Location Address 3": "",
        "Location City": "Plant City",
        "Location State": "FL",
        "Location ZIP": "33565",
        "Location County": "39",  # Hillsborough
        "License Number": "BEV3900001",
        "Primary Status": "20",  # Current/Active
        "Secondary Status": "20",
        "Original Licensure Date": "",
        "Effective Date": "01/01/2020",
        "Expiration Date": "09/30/2027",
    }
    row.update(overrides)
    return row


def _florida_abt_csv_text(rows: list[dict]) -> str:
    import csv
    import io

    fieldnames = list(rows[0].keys())
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


@pytest.fixture()
def florida_source(db_session):
    source = DataSource(name="Florida ABT Feed", kind=DataSourceKind.FLORIDA_ABT)
    db_session.add(source)
    db_session.commit()
    return source


def _mock_florida_download(csv_text: str):
    from unittest.mock import MagicMock

    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.content = csv_text.encode("latin-1")
    return mock_response


class TestFloridaAbtImporter:
    def test_imports_a_matching_active_in_range_record(self, db_session, florida_source):
        csv_text = _florida_abt_csv_text([_florida_abt_csv_row()])

        with (
            patch("app.services.data_sources.httpx.Client") as mock_client_cls,
            patch(
                "app.services.data_sources.geocode_address",
                return_value=(HOME_BASE_LAT, HOME_BASE_LON),
            ),
        ):
            mock_client = mock_client_cls.return_value.__enter__.return_value
            mock_client.get.return_value = _mock_florida_download(csv_text)

            stats = refresh_data_source(db_session, florida_source)

        assert stats["created"] == 1
        prospects = db_session.query(Prospect).all()
        assert len(prospects) == 1
        assert prospects[0].name == "Test Restaurant"
        assert prospects[0].account_type == AccountType.RESTAURANT
        assert prospects[0].external_ref == "BEV3900001"
        assert prospects[0].source_id == florida_source.id

    def test_stores_the_license_attributes_the_command_line_importer_stores(self, db_session, florida_source):
        """AC-1.9.1: a stored prospect keeps its attributes from the license
        file, the same ones app/db/import_prospects.py stores."""
        csv_text = _florida_abt_csv_text(
            [
                _florida_abt_csv_row(
                    **{
                        "Location Address 1": "123 MAIN ST",
                        "Location Address 2": "STE 4",
                        "Location ZIP": "33565-1234",
                    }
                )
            ]
        )

        with (
            patch("app.services.data_sources.httpx.Client") as mock_client_cls,
            patch(
                "app.services.data_sources.geocode_address",
                return_value=(HOME_BASE_LAT, HOME_BASE_LON),
            ),
        ):
            mock_client = mock_client_cls.return_value.__enter__.return_value
            mock_client.get.return_value = _mock_florida_download(csv_text)

            refresh_data_source(db_session, florida_source)

        prospect = db_session.query(Prospect).one()
        assert prospect.license_number == "BEV3900001"
        assert prospect.license_series == "4COP"
        assert prospect.street_address == "123 Main St, Ste 4"
        assert prospect.zip_code == "33565"

    def test_skips_records_outside_the_nearby_counties(self, db_session, florida_source):
        csv_text = _florida_abt_csv_text([_florida_abt_csv_row(**{"Location County": "23"})])  # Dade (Miami)

        with (
            patch("app.services.data_sources.httpx.Client") as mock_client_cls,
            patch("app.services.data_sources.geocode_address") as mock_geocode,
        ):
            mock_client = mock_client_cls.return_value.__enter__.return_value
            mock_client.get.return_value = _mock_florida_download(csv_text)

            stats = refresh_data_source(db_session, florida_source)

        assert stats["created"] == 0
        mock_geocode.assert_not_called()  # never even attempted -- filtered before geocoding

    def test_skips_inactive_licenses(self, db_session, florida_source):
        csv_text = _florida_abt_csv_text([_florida_abt_csv_row(**{"Primary Status": "99"})])

        with patch("app.services.data_sources.httpx.Client") as mock_client_cls:
            mock_client = mock_client_cls.return_value.__enter__.return_value
            mock_client.get.return_value = _mock_florida_download(csv_text)

            stats = refresh_data_source(db_session, florida_source)

        assert stats["created"] == 0

    def test_skips_unmapped_license_series(self, db_session, florida_source):
        csv_text = _florida_abt_csv_text([_florida_abt_csv_row(Series="SBX")])  # bowling alley, not mapped

        with patch("app.services.data_sources.httpx.Client") as mock_client_cls:
            mock_client = mock_client_cls.return_value.__enter__.return_value
            mock_client.get.return_value = _mock_florida_download(csv_text)

            stats = refresh_data_source(db_session, florida_source)

        assert stats["created"] == 0

    def test_skips_records_outside_the_actual_radius_even_within_a_nearby_county(self, db_session, florida_source):
        csv_text = _florida_abt_csv_text([_florida_abt_csv_row()])
        # Far outside 50mi, even though the county code passed the coarse filter.
        far_away = (HOME_BASE_LAT + 5.0, HOME_BASE_LON)

        with (
            patch("app.services.data_sources.httpx.Client") as mock_client_cls,
            patch("app.services.data_sources.geocode_address", return_value=far_away),
        ):
            mock_client = mock_client_cls.return_value.__enter__.return_value
            mock_client.get.return_value = _mock_florida_download(csv_text)

            stats = refresh_data_source(db_session, florida_source)

        assert stats["created"] == 0

    def test_keeps_a_record_past_the_prospect_radius_that_sits_near_an_a_account(self, db_session, florida_source):
        """AC-1.9.1: the configured reach is 50mi, or out to the 80mi service
        radius within 5mi of an A/B account -- the same within_reach rule as
        the command-line importer, not a flat 50mi cut."""
        from datetime import datetime, timedelta, timezone

        from app.db.models import Rep, Visit
        from app.services.distance import haversine_miles
        from app.services.grading import grade_all_accounts

        miles_per_degree_lat = haversine_miles(0, 0, 1, 0)
        near_account = (HOME_BASE_LAT + 60 / miles_per_degree_lat, HOME_BASE_LON)
        no_account_nearby = (HOME_BASE_LAT - 60 / miles_per_degree_lat, HOME_BASE_LON)
        assert haversine_miles(HOME_BASE_LAT, HOME_BASE_LON, *near_account) > 50

        today = datetime.now(tz=timezone.utc).date()
        rep = Rep(name="Test Rep")
        account = Account(
            name="Strong Store",
            account_type=AccountType.LIQUOR_STORE,
            city="Far Town",
            rep=rep,
            latitude=near_account[0],
            longitude=near_account[1] + 0.01,
        )
        db_session.add_all([rep, account])
        for weeks in range(10):
            db_session.add(
                Visit(account=account, rep=rep, visit_date=today - timedelta(days=5 + 14 * weeks), sale_amount=500.0)
            )
        db_session.commit()
        assert grade_all_accounts(db_session, today)[account.id].grade == "A"

        csv_text = _florida_abt_csv_text(
            [
                _florida_abt_csv_row(**{"License Number": "BEV3900001", "Location Address 1": "1 Near Rd"}),
                _florida_abt_csv_row(**{"License Number": "BEV3900002", "Location Address 1": "2 Lone Rd"}),
            ]
        )
        coords = {"1 Near Rd": near_account, "2 Lone Rd": no_account_nearby}

        with (
            patch("app.services.data_sources.httpx.Client") as mock_client_cls,
            patch(
                "app.services.data_sources.geocode_address",
                side_effect=lambda address, city, client=None: coords[address],
            ),
        ):
            mock_client = mock_client_cls.return_value.__enter__.return_value
            mock_client.get.return_value = _mock_florida_download(csv_text)

            stats = refresh_data_source(db_session, florida_source)

        assert stats["created"] == 1
        assert [p.external_ref for p in db_session.query(Prospect).all()] == ["BEV3900001"]

    def test_does_not_recreate_a_record_already_imported(self, db_session, florida_source):
        csv_text = _florida_abt_csv_text([_florida_abt_csv_row()])

        with (
            patch("app.services.data_sources.httpx.Client") as mock_client_cls,
            patch(
                "app.services.data_sources.geocode_address",
                return_value=(HOME_BASE_LAT, HOME_BASE_LON),
            ),
        ):
            mock_client = mock_client_cls.return_value.__enter__.return_value
            mock_client.get.return_value = _mock_florida_download(csv_text)

            refresh_data_source(db_session, florida_source)
            second_stats = refresh_data_source(db_session, florida_source)

        assert second_stats["created"] == 0
        assert db_session.query(Prospect).count() == 1

    def test_does_not_store_again_a_license_the_command_line_importer_stored(self, db_session, florida_source):
        """AC-1.9.1 / DR-8: a prospect is unique by license number, whichever
        import path stored it first."""
        db_session.add(
            Prospect(
                name="Test Restaurant",
                account_type=AccountType.RESTAURANT,
                city="Plant City",
                latitude=HOME_BASE_LAT,
                longitude=HOME_BASE_LON,
                license_number="BEV3900001",
            )
        )
        db_session.commit()
        csv_text = _florida_abt_csv_text([_florida_abt_csv_row()])

        with (
            patch("app.services.data_sources.httpx.Client") as mock_client_cls,
            patch(
                "app.services.data_sources.geocode_address",
                return_value=(HOME_BASE_LAT, HOME_BASE_LON),
            ),
        ):
            mock_client = mock_client_cls.return_value.__enter__.return_value
            mock_client.get.return_value = _mock_florida_download(csv_text)

            stats = refresh_data_source(db_session, florida_source)

        assert stats["created"] == 0
        assert stats["skipped"] == 1
        assert db_session.query(Prospect).count() == 1

    def test_reports_how_many_rows_it_left_out_and_why(self, db_session, florida_source):
        """TC-1.9.1 inspects the rejection totals: repeated licenses, rows
        outside the prospect reach, and inactive or ineligible rows are each
        counted, and the counts reach the message the Data Sources screen
        shows."""
        far_away = (HOME_BASE_LAT + 5.0, HOME_BASE_LON)
        csv_text = _florida_abt_csv_text(
            [
                _florida_abt_csv_row(**{"License Number": "BEV3900001"}),
                _florida_abt_csv_row(**{"License Number": "BEV3900001"}),  # repeated
                _florida_abt_csv_row(**{"License Number": "BEV3900002", "Location County": "23"}),  # Dade
                _florida_abt_csv_row(**{"License Number": "BEV3900003", "Location Address 1": "3 Far Rd"}),
                _florida_abt_csv_row(**{"License Number": "BEV3900004", "Primary Status": "99"}),
                _florida_abt_csv_row(**{"License Number": "BEV3900005", "Series": "SBX"}),
                _florida_abt_csv_row(**{"License Number": "BEV3900006", "Location Address 1": "6 Lost Rd"}),
            ]
        )
        coords = {"123 Main St": (HOME_BASE_LAT, HOME_BASE_LON), "3 Far Rd": far_away, "6 Lost Rd": None}

        with (
            patch("app.services.data_sources.httpx.Client") as mock_client_cls,
            patch(
                "app.services.data_sources.geocode_address",
                side_effect=lambda address, city, client=None: coords[address],
            ),
        ):
            mock_client = mock_client_cls.return_value.__enter__.return_value
            mock_client.get.return_value = _mock_florida_download(csv_text)

            stats = refresh_data_source(db_session, florida_source)

        assert {key: stats[key] for key in ("created", "skipped", "out_of_reach", "ineligible", "unplaced")} == {
            "created": 1,
            "skipped": 1,
            "out_of_reach": 2,
            "ineligible": 2,
            "unplaced": 1,
        }
        assert florida_source.last_refresh_message == (
            "Added 1 new prospect(s), skipped 1 already-seen record(s). "
            "Left out 2 outside the prospect reach, 2 inactive or ineligible, "
            "1 the geocoder couldn't place."
        )

    def test_records_success_status_on_the_source(self, db_session, florida_source):
        csv_text = _florida_abt_csv_text([_florida_abt_csv_row()])

        with (
            patch("app.services.data_sources.httpx.Client") as mock_client_cls,
            patch(
                "app.services.data_sources.geocode_address",
                return_value=(HOME_BASE_LAT, HOME_BASE_LON),
            ),
        ):
            mock_client = mock_client_cls.return_value.__enter__.return_value
            mock_client.get.return_value = _mock_florida_download(csv_text)

            refresh_data_source(db_session, florida_source)

        assert florida_source.last_refresh_status == "success"
        assert florida_source.last_refreshed_at is not None

    def test_records_error_status_when_the_download_fails(self, db_session, florida_source):
        import httpx

        with patch("app.services.data_sources.httpx.Client") as mock_client_cls:
            mock_client = mock_client_cls.return_value.__enter__.return_value
            mock_client.get.side_effect = httpx.ConnectError("connection refused")

            stats = refresh_data_source(db_session, florida_source)

        assert florida_source.last_refresh_status == "error"
        assert stats["created"] == 0


@pytest.fixture()
def csv_source(db_session):
    source = DataSource(name="Keel Export", kind=DataSourceKind.CSV_UPLOAD)
    db_session.add(source)
    db_session.commit()
    return source


class TestCsvUploadImporter:
    def test_imports_a_route_sheet_through_the_existing_csv_source(self, db_session, csv_source):
        csv_source.uploaded_content = (
            "Account Name,Address,Suggested Service Frequency,Rep\n"
            "Route Store,1 Example St,Weekly,Avery\n"
        )

        stats = refresh_data_source(db_session, csv_source)

        assert stats["route_sheet"] is True
        assert stats["requires_approval"] is True
        assert stats["created"] == 0
        assert db_session.query(Account).filter_by(name="Route Store").count() == 0

        stats = refresh_data_source(db_session, csv_source, approve=True)

        assert stats["created"] == 1
        account = db_session.query(Account).filter_by(name="Route Store").one()
        # The sheet's frequency is history, not a manager's pinned interval (AGENTS D24).
        assert account.override_interval_days is None
        assert account.route_snapshot.source_service_frequency == "Weekly"

    def test_imports_a_row_with_explicit_coordinates(self, db_session, csv_source):
        csv_source.uploaded_content = (
            "name,account_type,city,latitude,longitude\n" "Test Liquor Store,liquor_store,Dover,28.05,-82.15\n"
        )
        stats = refresh_data_source(db_session, csv_source)

        assert stats["created"] == 1
        prospect = db_session.query(Prospect).one()
        assert prospect.name == "Test Liquor Store"
        assert prospect.account_type == AccountType.LIQUOR_STORE
        assert prospect.latitude == 28.05

    def test_geocodes_a_row_with_only_an_address(self, db_session, csv_source):
        csv_source.uploaded_content = (
            "name,account_type,city,address\n" "Test Bar,bar,Plant City,123 Main St\n"
        )

        with patch(
            "app.services.data_sources.geocode_address",
            return_value=(HOME_BASE_LAT, HOME_BASE_LON),
        ) as mock_geocode:
            stats = refresh_data_source(db_session, csv_source)

        assert stats["created"] == 1
        mock_geocode.assert_called_once()

    def test_rejects_upload_missing_required_columns(self, db_session, csv_source):
        csv_source.uploaded_content = "name,city\nTest,Plant City\n"

        stats = refresh_data_source(db_session, csv_source)

        assert stats["created"] == 0
        assert any("account_type" in e for e in stats["errors"])

    def test_skips_a_row_with_an_invalid_account_type(self, db_session, csv_source):
        csv_source.uploaded_content = (
            "name,account_type,city,latitude,longitude\n" "Test Place,winery,Dover,28.05,-82.15\n"
        )
        stats = refresh_data_source(db_session, csv_source)

        assert stats["created"] == 0
        assert any("invalid account_type" in e for e in stats["errors"])
        assert "invalid account_type" in (csv_source.last_refresh_message or "")

    def test_dedupes_on_explicit_external_id_across_refreshes(self, db_session, csv_source):
        csv_source.uploaded_content = (
            "external_id,name,account_type,city,latitude,longitude\n"
            "kf-001,Test Grocery,grocery,Dover,28.05,-82.15\n"
        )
        refresh_data_source(db_session, csv_source)
        second_stats = refresh_data_source(db_session, csv_source)

        assert second_stats["created"] == 0
        assert db_session.query(Prospect).count() == 1

    def test_reports_no_uploaded_file_yet(self, db_session, csv_source):
        stats = refresh_data_source(db_session, csv_source)

        assert stats["created"] == 0
        assert any("No file has been uploaded" in e for e in stats["errors"])
