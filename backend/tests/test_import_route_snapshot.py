import csv
from datetime import date, datetime, timezone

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
        writer.writerow(["Publix #0386", "700 Example Road Plant City 33563", "$1,500.00", "10", "12", "$150.00", "4.00", "83.33%", "A", "Weekly", "1", "Grow", "Avery", ""])

    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    session_local = sessionmaker(bind=engine)
    db = session_local()
    try:
        avery = Rep(name="Avery", role=RepRole.SALES_UPSELL, hire_date=date(2020, 1, 1))
        account = Account(name="Publix #386", account_type=AccountType.GROCERY, city="Plant City", rep=avery)
        db.add(account)
        db.commit()

        result = import_route_snapshot.import_snapshot(source, db)
        assert result["matched"] == 1
        assert result["rep_updates"] == 0

        updated = db.query(Account).one()
        assert updated.street_address == "700 Example Road Plant City 33563"
        assert updated.zip_code == "33563"
        # Kept as history on the snapshot; never written as a pinned interval (AGENTS D24).
        assert updated.override_interval_days is None
        assert (updated.route_snapshot.source_grade, updated.route_snapshot.source_service_frequency) == ("A", "Weekly")

        result = import_route_snapshot.import_snapshot(source, db)
        assert result["updated"] == 0
        assert db.query(Account).count() == 1
    finally:
        db.close()


def test_route_snapshot_keeps_a_biweekly_frequency_as_history_not_a_pin(tmp_path):
    source = tmp_path / "route.csv"
    source.write_text(
        "Account Name,Address,Suggested Service Frequency,Rep\n"
        "New Market,1 Example St, Bi-Weekly, Blake\n",
        encoding="utf-8",
    )

    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        db.add(Rep(name="Blake", role=RepRole.ROUTE_PEDAL))
        db.commit()
        result = import_route_snapshot.import_snapshot(source, db, tmp_path / "review.csv")
        account = db.query(Account).filter_by(name="New Market").one()
        assert result["review_rows"] == 0
        assert account.override_interval_days is None
        assert account.route_snapshot.source_service_frequency == "Bi-Weekly"
    finally:
        db.close()


def test_route_snapshot_keeps_every_three_to_four_weeks_as_history_not_a_pin(tmp_path):
    source = tmp_path / "route.csv"
    source.write_text(
        "Account Name,Address,Suggested Service Frequency,Rep\n"
        "Seasonal Market,1 Example St,Every 3-4 Weeks, Casey\n",
        encoding="utf-8",
    )

    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        db.add(Rep(name="Casey", role=RepRole.ROUTE_PEDAL))
        db.commit()
        result = import_route_snapshot.import_snapshot(source, db, tmp_path / "review.csv")
        account = db.query(Account).filter_by(name="Seasonal Market").one()
        assert result["review_rows"] == 0
        assert account.override_interval_days is None
        assert account.route_snapshot.source_service_frequency == "Every 3-4 Weeks"
    finally:
        db.close()


def test_route_snapshot_inspects_format_drift_and_keeps_known_aliases(tmp_path):
    source = tmp_path / "changed-route.csv"
    source.write_text(
        "Customer Name,Customer Address,Service Frequency,Representative,New Column\n"
        "New Market,1 Example St,Weekly,Avery,ignored\n",
        encoding="utf-8",
    )

    report = import_route_snapshot.inspect_snapshot(source)
    assert report["requires_approval"] is True
    assert report["missing_columns"] == []
    assert report["unknown_columns"] == ["New Column"]
    assert report["renamed_columns"]
    assert import_route_snapshot.load_rows(source)[0]["Account Name"] == "New Market"


def _graded_store(db, name, monthly_sales):
    """An established account (first visited ~5 months ago) with the given sales."""
    from datetime import timedelta

    from app.db.models import Visit
    from app.services.grading import GRADE_LOOKBACK_DAYS

    today = datetime.now(tz=timezone.utc).date()
    rep = Rep(name=f"Rep for {name}", role=RepRole.ROUTE_PEDAL)
    account = Account(name=name, account_type=AccountType.BAR, city="Plant City", rep=rep)
    db.add_all([rep, account])
    db.flush()
    db.add(Visit(account=account, rep=rep, visit_date=today - timedelta(days=149), sale_amount=0.0))
    db.add(Visit(account=account, rep=rep, visit_date=today - timedelta(days=5),
                 sale_amount=round(monthly_sales * GRADE_LOOKBACK_DAYS / 30.44, 2)))
    db.commit()
    return account


def test_the_preview_lists_accounts_the_sheet_grades_differently_and_import_keeps_the_grade(tmp_path):
    from app.services.grading import grade_all_accounts

    source = tmp_path / "route.csv"
    source.write_text(
        "Account Name,Address,Class,Suggested Service Frequency,Rep\n"
        "Slow Bar,1 Main St,A,Weekly,\n"
        "Steady Bar,2 Main St,B,Bi-Weekly,\n",
        encoding="utf-8",
    )
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        slow = _graded_store(db, "Slow Bar", 20)  # grade D from its visits
        _graded_store(db, "Steady Bar", 300)  # grade B -- agrees with the sheet

        preview = import_route_snapshot.preview_snapshot(source, db)
        import_route_snapshot.import_snapshot(source, db, tmp_path / "review.csv")

        (difference,) = preview["grade_differences"]
        assert difference.startswith("Slow Bar: sheet says A, the app has D")
        assert any("graded differently" in line for line in preview["summary_lines"])
        assert grade_all_accounts(db, datetime.now(tz=timezone.utc).date())[slow.id].grade == "D"  # the sheet didn't change it
    finally:
        db.close()


def test_the_sheets_rep_must_be_an_active_rep_already_in_the_app(tmp_path):
    """Reps come from the Mobisoft import and the Reps screen, never from the
    sheet: an entry that names nobody (or a rep who has left) goes to review."""
    source = tmp_path / "route.csv"
    source.write_text(
        "Account Name,Address,Suggested Service Frequency,Rep\n"
        "First Market,1 Example St,Weekly,Avery\n"
        "Second Market,200 Main St,Weekly,Nobody We Know\n"
        "Third Market,300 Main St,Weekly,Drew\n",
        encoding="utf-8",
    )
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        db.add_all([Rep(name="Avery", role=RepRole.SALES_UPSELL), Rep(name="Drew", role=RepRole.ROUTE_PEDAL, is_active=False)])
        db.commit()

        result = import_route_snapshot.import_snapshot(source, db, tmp_path / "review.csv")

        owners = {a.name: a.rep.name for a in db.query(Account).all()}
        assert owners == {"First Market": "Avery", "Second Market": "Unassigned", "Third Market": "Unassigned"}
        assert sorted(r.name for r in db.query(Rep).all()) == ["Avery", "Drew", "Unassigned"]
        assert result["review_rows"] == 2
    finally:
        db.close()
