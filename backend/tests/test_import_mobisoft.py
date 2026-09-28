"""Specification 1.1.2's measure: import the same data twice and get zero
duplicate records. Runs against small fixture CSVs (never the real
sponsor export) with the module's engine/SessionLocal/file paths
monkeypatched to an isolated temp SQLite database.
"""

import csv
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import import_mobisoft
from app.db.models import Account, AccountType, Rep, Visit

MOBISOFT_HEADER = ["CustName", "ActiveAgent", "DocDate", "InvocieAmount", "Incentive"]


def _write_mobisoft_csv(path: Path, rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=MOBISOFT_HEADER)
        writer.writeheader()
        writer.writerows(rows)


def _write_empty_pinata_csv(path: Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["LOCATION_NAME", "ADDRESS"])
        writer.writeheader()


@pytest.fixture()
def import_env(tmp_path, monkeypatch):
    mobisoft_csv = tmp_path / "mobisoft.csv"
    pinata_csv = tmp_path / "pinata.csv"
    review_csv = tmp_path / "geocoding_review.csv"
    duplicate_csv = tmp_path / "duplicate_accounts_review.csv"

    _write_mobisoft_csv(
        mobisoft_csv,
        [
            {
                "CustName": "Bottles Pub",
                "ActiveAgent": "0001",
                "DocDate": "01152026",
                "InvocieAmount": "100.00",
                "Incentive": "",
            },
            {
                "CustName": "Bottles Pub",
                "ActiveAgent": "0001",
                "DocDate": "01222026",
                "InvocieAmount": "0.00",
                "Incentive": "New POD",
            },
        ],
    )
    _write_empty_pinata_csv(pinata_csv)

    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    session_local = sessionmaker(bind=engine)

    monkeypatch.setattr(import_mobisoft, "MOBISOFT_CSV", mobisoft_csv)
    monkeypatch.setattr(import_mobisoft, "PINATA_CSV", pinata_csv)
    monkeypatch.setattr(import_mobisoft, "REVIEW_CSV_OUT", review_csv)
    monkeypatch.setattr(import_mobisoft, "DUPLICATE_REVIEW_CSV_OUT", duplicate_csv)
    monkeypatch.setattr(import_mobisoft, "engine", engine)
    monkeypatch.setattr(import_mobisoft, "SessionLocal", session_local)

    return {"session_local": session_local, "review_csv": review_csv, "duplicate_csv": duplicate_csv}


def test_import_is_idempotent_on_a_second_run(import_env):
    import_mobisoft.import_data()
    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        assert db.query(Rep).count() == 4  # the 4 placeholder agent codes, not doubled
        assert db.query(Account).count() == 1
        assert db.query(Visit).count() == 2
    finally:
        db.close()


def test_import_adds_genuinely_new_visits_on_a_later_run_with_more_rows(import_env):
    import_mobisoft.import_data()

    # A later export with one more row for the same customer -- the two
    # original rows shouldn't be re-inserted, but the new one should be.
    _write_mobisoft_csv(
        import_mobisoft.MOBISOFT_CSV,
        [
            {
                "CustName": "Bottles Pub",
                "ActiveAgent": "0001",
                "DocDate": "01152026",
                "InvocieAmount": "100.00",
                "Incentive": "",
            },
            {
                "CustName": "Bottles Pub",
                "ActiveAgent": "0001",
                "DocDate": "01222026",
                "InvocieAmount": "0.00",
                "Incentive": "New POD",
            },
            {
                "CustName": "Bottles Pub",
                "ActiveAgent": "0001",
                "DocDate": "02012026",
                "InvocieAmount": "75.00",
                "Incentive": "",
            },
        ],
    )
    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        assert db.query(Account).count() == 1
        assert db.query(Visit).count() == 3
    finally:
        db.close()


def test_import_writes_review_csvs(import_env):
    import_mobisoft.import_data()

    assert import_env["review_csv"].exists()
    assert import_env["duplicate_csv"].exists()


def test_find_fuzzy_duplicate_pairs_flags_similar_names_of_the_same_type():
    accounts = [
        Account(name="Publix #1681", account_type=AccountType.GROCERY, city="Lakeland", rep_id=1),
        Account(name="Publix1681", account_type=AccountType.GROCERY, city="Lakeland", rep_id=1),
        Account(name="Publix #1682", account_type=AccountType.GROCERY, city="Lakeland", rep_id=1),
    ]

    pairs = import_mobisoft.find_fuzzy_duplicate_pairs(accounts)

    names = {(a, b) for a, b, ratio in pairs}
    assert ("Publix #1681", "Publix1681") in names
    assert next(ratio for a, b, ratio in pairs if (a, b) == ("Publix #1681", "Publix1681")) == 1.0
    # Different store number -- must NOT be flagged as a likely duplicate
    # of #1681, even though the names are otherwise very similar.
    assert ("Publix #1681", "Publix #1682") not in names
    assert ("Publix1681", "Publix #1682") not in names


def test_find_fuzzy_duplicate_pairs_ignores_different_account_types():
    accounts = [
        Account(name="The Tap Room", account_type=AccountType.BAR, city="Dover", rep_id=1),
        Account(name="The Tap Room", account_type=AccountType.RESTAURANT, city="Dover", rep_id=1),
    ]

    pairs = import_mobisoft.find_fuzzy_duplicate_pairs(accounts)

    assert pairs == []
