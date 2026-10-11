import csv
from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import import_route_snapshot
from app.db.base import Base
from app.db.models import Account, AccountType, Rep, RepRole


def test_route_snapshot_updates_safe_fields_and_is_idempotent(tmp_path):
    source = tmp_path / "route.csv"
    with source.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Account Name", "Address", "Total Sales ($)", "Sales Visits", "Total Visits", "Sales Per Visit", "Sales Frequency (per month)", "Sale percent per visit", "Class", "Suggested Service Frequency", "Route Priority", "Action", "Rep", "Notes"])
        writer.writerow(["Publix #0793", "2515 Thonotosassa Road Plant City 33563", "$2,294.00", "14", "19", "$120.74", "5.75", "73.68%", "A", "Weekly", "1", "Grow", "Carlos", ""])

    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    session_local = sessionmaker(bind=engine)
    db = session_local()
    try:
        carlos = Rep(name="Carlos", role=RepRole.SALES_UPSELL, hire_date=date(2020, 1, 1))
        account = Account(name="Publix #793", account_type=AccountType.GROCERY, city="Plant City", rep=carlos)
        db.add(account)
        db.commit()

        result = import_route_snapshot.import_snapshot(source, db)
        assert result["matched"] == 1
        assert result["rep_updates"] == 0
        assert result["cadence_updates"] == 1

        updated = db.query(Account).one()
        assert updated.street_address == "2515 Thonotosassa Road Plant City 33563"
        assert updated.zip_code == "33563"
        assert updated.override_interval_days == 7

        result = import_route_snapshot.import_snapshot(source, db)
        assert result["updated"] == 0
        assert db.query(Account).count() == 1
    finally:
        db.close()


def test_route_snapshot_normalizes_hyphenated_biweekly_frequency(tmp_path):
    source = tmp_path / "route.csv"
    source.write_text(
        "Account Name,Address,Suggested Service Frequency,Rep\n"
        "New Market,100 Main St, Bi-Weekly, Mohamed\n",
        encoding="utf-8",
    )

    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        result = import_route_snapshot.import_snapshot(source, db, tmp_path / "review.csv")
        account = db.query(Account).filter_by(name="New Market").one()
        assert result["review_rows"] == 0
        assert account.override_interval_days == 14
    finally:
        db.close()


def test_route_snapshot_normalizes_every_three_to_four_weeks(tmp_path):
    source = tmp_path / "route.csv"
    source.write_text(
        "Account Name,Address,Suggested Service Frequency,Rep\n"
        "Seasonal Market,100 Main St,Every 3-4 Weeks, Peter\n",
        encoding="utf-8",
    )

    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        result = import_route_snapshot.import_snapshot(source, db, tmp_path / "review.csv")
        account = db.query(Account).filter_by(name="Seasonal Market").one()
        assert result["review_rows"] == 0
        assert account.override_interval_days == 28
    finally:
        db.close()


def test_route_snapshot_inspects_format_drift_and_keeps_known_aliases(tmp_path):
    source = tmp_path / "changed-route.csv"
    source.write_text(
        "Customer Name,Customer Address,Service Frequency,Representative,New Column\n"
        "New Market,100 Main St,Weekly,Carlos,ignored\n",
        encoding="utf-8",
    )

    report = import_route_snapshot.inspect_snapshot(source)
    assert report["requires_approval"] is True
    assert report["missing_columns"] == []
    assert report["unknown_columns"] == ["New Column"]
    assert report["renamed_columns"]
    assert import_route_snapshot.load_rows(source)[0]["Account Name"] == "New Market"
