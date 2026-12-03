"""Uploading a QuickBooks Sales by Customer Summary through the API.

Runs the real app against an in-memory SQLite database with invented
customers. The workbook is built in the test, the same shape as the
sponsor's export: title block, month header, one row per customer, TOTAL
row and footer.
"""

import base64
import io
from datetime import datetime, timedelta, timezone

import openpyxl
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base, get_db
from app.db.models import (
    Account,
    AccountGradeHistory,
    AccountType,
    MonthlySales,
    Rep,
    RepRole,
    Visit,
)
from app.main import app

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


@pytest.fixture()
def env():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_local = sessionmaker(bind=engine, autoflush=False)

    def override_get_db():
        db = session_local()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    yield {"client": TestClient(app), "db": session_local}
    app.dependency_overrides.clear()


def _workbook(year: int, customers: list[tuple[str, dict[str, float]]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Keel Farms"])
    ws.append(["Sales by Customer Summary"])
    ws.append([f"January-December, {year}"])
    ws.append([])
    ws.append(["", *[f"{m} {year}" for m in MONTHS], "Total"])
    for name, by_month in customers:
        row = [by_month.get(m) for m in MONTHS]
        ws.append([name, *row, sum(v for v in row if v)])
    ws.append(["TOTAL", *([None] * 12), 999999])
    ws.append([])
    ws.append(["Accrual Basis Monday, January 5, 2026 09:00 AM GMT-05:00"])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _body(content: bytes, filename: str = "2025 Sales Data.xlsx") -> dict:
    return {"filename": filename, "content_base64": base64.b64encode(content).decode()}


def _add_account(env, name: str, monthly_visits: float = 0.0) -> int:
    """An account with a visit 100 days ago (past its first 60 days), so
    it has a real grade."""
    db = env["db"]()
    try:
        rep = Rep(name="Avery", role=RepRole.SALES_UPSELL)
        account = Account(name=name, account_type=AccountType.BAR, city="Dover", rep=rep, quickbooks_name=name)
        db.add_all([rep, account])
        db.flush()
        db.add(Visit(account=account, rep=rep, visit_date=datetime.now(tz=timezone.utc).date() - timedelta(days=100), sale_amount=monthly_visits))
        db.commit()
        return account.id
    finally:
        db.close()


SALES_2025 = [
    ("Harbor Tap House", {"Jan": 400.0, "Mar": 250.5}),
    ("Pinecrest Liquors", {"Feb": 0.0}),
    ("Old Mill Market", {"Jun": 900.0, "Jul": 900.0}),
]


def test_a_preview_shows_what_the_file_would_change_and_saves_nothing(env):
    _add_account(env, "Harbor Tap House")

    res = env["client"].post("/api/imports/quickbooks/preview", json=_body(_workbook(2025, SALES_2025)))

    assert res.status_code == 200
    body = res.json()
    assert (body["years"], body["customers"], body["customer_months"]) == ([2025], 3, 5)
    assert (body["months_added"], body["months_updated"], body["months_unchanged"]) == (5, 0, 0)
    assert (body["linked_customers"], body["unlinked_customers"]) == (1, 2)
    # Biggest customers with no account first.
    assert body["unlinked"] == [
        {"customer": "Old Mill Market", "total": 1800.0},
        {"customer": "Pinecrest Liquors", "total": 0.0},
    ]
    db = env["db"]()
    try:
        assert db.query(MonthlySales).count() == 0
    finally:
        db.close()


def test_applying_saves_the_months_linked_to_accounts_and_again_changes_nothing(env):
    account_id = _add_account(env, "Harbor Tap House")
    body = _body(_workbook(2025, SALES_2025))

    first = env["client"].post("/api/imports/quickbooks/apply", json=body).json()
    second = env["client"].post("/api/imports/quickbooks/apply", json=body).json()

    assert (first["months_added"], first["months_updated"]) == (5, 0)
    assert (second["months_added"], second["months_updated"], second["months_unchanged"]) == (0, 0, 5)
    db = env["db"]()
    try:
        rows = db.query(MonthlySales).filter_by(customer_name="Harbor Tap House").all()
        assert sorted((r.month, r.amount, r.account_id) for r in rows) == [(1, 400.0, account_id), (3, 250.5, account_id)]
        assert db.query(MonthlySales).count() == 5
    finally:
        db.close()


def test_a_corrected_amount_updates_the_month_in_place(env):
    _add_account(env, "Harbor Tap House")
    env["client"].post("/api/imports/quickbooks/apply", json=_body(_workbook(2025, SALES_2025)))

    corrected = [("Harbor Tap House", {"Jan": 450.0, "Mar": 250.5})]
    res = env["client"].post("/api/imports/quickbooks/apply", json=_body(_workbook(2025, corrected))).json()

    assert (res["months_added"], res["months_updated"], res["months_unchanged"]) == (0, 1, 1)


def test_last_years_sales_are_reflected_in_the_grades_the_apply_records(env):
    """A D account that sold well last year is Drop, not Call Only (S-2.1):
    the upload records the grade with last year's figure in its reason."""
    account_id = _add_account(env, "Old Mill Market")

    res = env["client"].post("/api/imports/quickbooks/apply", json=_body(_workbook(datetime.now(tz=timezone.utc).date().year - 1, SALES_2025)))

    assert res.status_code == 200
    db = env["db"]()
    try:
        (row,) = db.query(AccountGradeHistory).filter_by(account_id=account_id).all()
        assert row.grade == "D"
        assert "$1,800" in row.reason
    finally:
        db.close()
    assert res.json()["graded_first_time"] == 1


@pytest.mark.parametrize(
    ("content", "detail"),
    [
        (b"not a workbook at all", "not an .xlsx workbook"),
        (None, "no month header row found"),
    ],
)
def test_a_file_that_is_not_a_sales_summary_is_refused_with_the_reason(env, content, detail):
    if content is None:
        wb = openpyxl.Workbook()
        wb.active.append(["just", "some", "cells"])
        out = io.BytesIO()
        wb.save(out)
        content = out.getvalue()

    res = env["client"].post("/api/imports/quickbooks/preview", json=_body(content, "sales.xlsx"))

    assert res.status_code == 422
    assert detail in res.json()["detail"]
    assert res.json()["detail"].startswith("sales.xlsx:")
