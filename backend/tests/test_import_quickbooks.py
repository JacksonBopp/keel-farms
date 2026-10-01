"""QuickBooks "Sales by Customer Summary" import (Specification 1.1.1).
Fixture workbooks mirror the real export's layout -- never the real data.
"""

import openpyxl
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import import_quickbooks
from app.db.base import Base
from app.db.models import Account, AccountType, MonthlySales, Rep, RepRole


def _write_summary(path, year, customers):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["SIX STARS BEVERAGE COMPANY LLC"])
    ws.append(["Sales by Customer Summary"])
    ws.append([f"January-December, {year}"])
    ws.append([])
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    ws.append(["", *[f"{m} {year}" for m in months], "Total"])
    for name, monthly in customers:
        ws.append([name, *monthly, sum(v for v in monthly if v)])
    ws.append(["TOTAL", *([None] * 12), 999999])
    ws.append([])
    ws.append(["Accrual Basis Friday, September 18, 2026 01:29 PM GMT-04:00"])
    wb.save(path)


def _months(**values):
    order = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    return [values.get(m) for m in order]


def test_parse_skips_the_total_row_but_keeps_customers_named_total(tmp_path):
    path = tmp_path / "2025 Sales Data.xlsx"
    _write_summary(
        path,
        2025,
        [
            ("Total Wine #0901 Tampa", _months(jan=500.0, mar=250.5)),
            ("Bottles Pub", _months(feb=0)),
        ],
    )

    records = import_quickbooks.parse_sales_summary(path)

    assert sorted(records) == [
        ("Bottles Pub", 2025, 2, 0.0),
        ("Total Wine #0901 Tampa", 2025, 1, 500.0),
        ("Total Wine #0901 Tampa", 2025, 3, 250.5),
    ]


def test_parse_rejects_a_file_without_a_month_header(tmp_path):
    path = tmp_path / "not a summary.xlsx"
    wb = openpyxl.Workbook()
    wb.active.append(["just", "some", "cells"])
    wb.save(path)

    with pytest.raises(ValueError):
        import_quickbooks.parse_sales_summary(path)


@pytest.fixture()
def qb_env(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    session_local = sessionmaker(bind=engine)

    db = session_local()
    rep = Rep(name="Carlos", role=RepRole.SALES_UPSELL, agent_code="0001")
    db.add(rep)
    db.flush()
    db.add(
        Account(
            name="Beef O Bradys",
            account_type=AccountType.RESTAURANT,
            city="Tampa",
            rep=rep,
            quickbooks_name="Beef O'Brady's New Port Richey",
        )
    )
    db.commit()
    db.close()

    qb_dir = tmp_path / "quickbooks"
    qb_dir.mkdir()
    _write_summary(
        qb_dir / "2024 Sales Data.xlsx",
        2024,
        [("Beef O'Brady's New Port Richey", _months(jan=100.0)), ("Old Customer LLC", _months(jun=50.0))],
    )
    _write_summary(qb_dir / "2025 Sales Data.xlsx", 2025, [("Beef O'Brady's New Port Richey", _months(jan=120.0))])

    monkeypatch.setattr(import_quickbooks, "QUICKBOOKS_DIR", qb_dir)
    monkeypatch.setattr(import_quickbooks, "UNLINKED_CSV_OUT", tmp_path / "unlinked.csv")
    monkeypatch.setattr(import_quickbooks, "engine", engine)
    monkeypatch.setattr(import_quickbooks, "SessionLocal", session_local)
    return {"session_local": session_local, "tmp_path": tmp_path}


def test_import_links_sales_to_the_account_by_its_quickbooks_name(qb_env):
    import_quickbooks.import_quickbooks()

    db = qb_env["session_local"]()
    try:
        account = db.query(Account).one()
        assert sorted((s.year, s.month, s.amount) for s in account.monthly_sales) == [(2024, 1, 100.0), (2025, 1, 120.0)]
        orphan = db.query(MonthlySales).filter_by(customer_name="Old Customer LLC").one()
        assert orphan.account_id is None
    finally:
        db.close()


def test_import_is_idempotent(qb_env):
    import_quickbooks.import_quickbooks()
    import_quickbooks.import_quickbooks()

    db = qb_env["session_local"]()
    try:
        assert db.query(MonthlySales).count() == 3
    finally:
        db.close()


def test_customers_without_a_2026_account_are_listed(qb_env):
    import_quickbooks.import_quickbooks()

    lines = (qb_env["tmp_path"] / "unlinked.csv").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "quickbooks_customer,sales_2024,sales_2025,last_year_with_sales"
    assert lines[1] == "Old Customer LLC,50.0,0.0,2024"
