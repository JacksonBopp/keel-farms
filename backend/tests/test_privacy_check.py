"""Release scope uses corroborated records. All reference values here are synthetic."""

import subprocess
from datetime import date
from zipfile import ZipFile

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import privacy_check
from app.db.base import Base
from app.db.models import Account, AccountType, MonthlySales, Rep, RepRole, RouteSnapshot, Visit


@pytest.fixture()
def reference_db(monkeypatch):
    with create_engine("sqlite:///:memory:").connect() as connection:
        Base.metadata.create_all(connection)
        with Session(connection) as session:
            rep = Rep(name="Quinn", agent_code="0097", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
            account = Account(
                name="Marlin's Taproom", quickbooks_name="Marlins Taproom LLC",
                mobisoft_code="67934", account_type=AccountType.BAR, city="Dover",
                street_address="4471 Example Road", rep=rep,
            )
            session.add(account)
            session.flush()
            session.add_all([
                Visit(account_id=account.id, rep_id=rep.id, visit_date=date(2026, 8, 17), sale_amount=293.77),
                MonthlySales(account_id=account.id, customer_name="Marlins Taproom LLC", year=2025, month=5, amount=543.29),
                RouteSnapshot(
                    account_id=account.id, source_file="sample.csv", total_sales=3254.17,
                    sales_visits=17, total_visits=29, sales_per_visit=191.42,
                    sales_frequency_per_month=1.4, sale_percent_per_visit=.5862,
                    notes="Inventory review uses the separate Wednesday window",
                ),
            ])
            session.commit()
            yield session


def test_public_examples_and_incidental_numbers_are_accepted(reference_db):
    evidence = privacy_check.load_evidence(reference_db)
    files = [
        ("notes.md", b"Quinn, Publix #0097, 4471 Example Rd\nMarlins Taproom LLC has a public store listing.\n"),
        ("examples.py", b"seller = 'Marlins Taproom LLC'\nillustration = [3254.17, 17, 29]\n"),
        ("test_fixture.csv", b"name,custcode,amount\nSynthetic Outlet,67934,293.77\n"),
        ("backend/.env.example", b"QUICKBOOKS_CLIENT_SECRET=\n" + b"API_KEY=example_local_key\n"),
    ]

    assert privacy_check.check_files(files, evidence) == set()


def test_financial_records_require_corresponding_fields_in_the_same_record(reference_db):
    evidence = privacy_check.load_evidence(reference_db)
    files = [
        ("snapshot.py", b"""row = [
            "Marlin's Taproom",
            "3,254.17",
            "17",
            "29",
        ]"""),
        ("visits.json", b"""[
          {"name": "Marlin's Taproom", "visit_date": "2026-08-17",
           "sale_amount": 293.77}
        ]"""),
        ("monthly.csv", b"name,month,amount\nMarlins Taproom LLC,2025-05,543.29\n"),
    ]

    assert {finding.kind for finding in privacy_check.check_files(files, evidence)} == {
        "customer monthly sale", "customer route-sheet figures", "customer visit sale",
    }


def test_private_operational_data_requires_a_name_and_matching_private_information(reference_db):
    evidence = privacy_check.load_evidence(reference_db)
    files = [
        ("accounts.csv", b"Customer Name,CustCode\nMarlin's Taproom,67934\n"),
        ("reps.json", b'{"name": "Quinn", "agent_code": "0097"}'),
        ("notes.md", b"Marlin's Taproom: Inventory review uses the separate Wednesday window"),
        ("public.md", b"Quinn and Marlin's Taproom. Example code 0097.\n"),
    ]

    assert privacy_check.check_files(files, evidence) == {
        privacy_check.Finding("accounts.csv", 2, "private customer code"),
        privacy_check.Finding("reps.json", 1, "private representative code"),
        privacy_check.Finding("notes.md", 1, "private account note"),
    }


def test_release_artifacts_and_credential_material_are_checked(reference_db):
    evidence = privacy_check.load_evidence(reference_db)
    settings = b"postgresql://" + b"operator:demo-only-combination@database.invalid/office"
    token = b"PUBLIC_PLACEHOLDER=example_value\nSECOND_API_KEY=" + b"release-unit-test-" + b"8FpQ0DSBcY1p"  # pragma: allowlist secret
    files = [
        ("Keel-Farms/backend/data/raw/export.csv", b"private input store"),
        ("copy.bin", b"PGDMP\x00"),
        ("backend/.env", b"other settings"),
        ("credentials.txt", settings),
        ("keys.txt", token),
        ("downloads/example.xlsx", b"unreviewed spreadsheet"),
        ("nested.zip", b"archive"),
    ]
    assert {f.kind for f in privacy_check.check_files(files, evidence)} == {
        "credential material", "environment file", "nested archive",
        "private export or database artifact", "private working file",
    }


def test_source_scan_reads_tracked_files_and_zip_checks_bundled_files(tmp_path, reference_db):
    evidence = privacy_check.load_evidence(reference_db)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "safe.md").write_text("Synthetic guide", encoding="utf-8")
    subprocess.run(["git", "add", "safe.md"], cwd=tmp_path, check=True)
    (tmp_path / ".env").write_text("private local file", encoding="utf-8")

    assert privacy_check.check_files(privacy_check.tracked_files(tmp_path), evidence) == set()

    package = tmp_path / "package.zip"
    with ZipFile(package, "w") as archive:
        archive.write(tmp_path / "safe.md", "Keel-Farms/safe.md")
        archive.writestr("Keel-Farms/backend/.env", "private local file")
    assert privacy_check.check_files(privacy_check.archive_files(package), evidence) == {
        privacy_check.Finding("Keel-Farms/backend/.env", 1, "environment file"),
    }


def test_archive_with_parent_traversal_cannot_be_attested(tmp_path):
    package = tmp_path / "package.zip"
    with ZipFile(package, "w") as archive:
        archive.writestr("../outside", "hello")
    with pytest.raises(ValueError, match="unsafe archive member"):
        list(privacy_check.archive_files(package))


def test_paths_that_contain_private_context_are_redacted(reference_db):
    evidence = privacy_check.load_evidence(reference_db)
    assert privacy_check.check_files([("Marlin's Taproom.sql", b"data")], evidence) == {
        privacy_check.Finding("[redacted path 1]", 1, "private export or database artifact"),
    }
