"""Uploading a Mobisoft export through the API: preview, apply, history.

Runs the real app against an in-memory SQLite database with the synthetic
export (tests/fixtures/), and every other input the importer reads pointed
at an empty temp folder -- never the real sponsor files.
"""

import base64

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes import imports as imports_route
from app.db import import_mobisoft
from app.db.base import Base, get_db
from app.db.models import ImportBatch, Rep, SourceRow, Visit
from app.main import app
from app.services import mobisoft_upload
from tests.mobisoft_fixture import FIXTURE, fixture_as_xlsx


@pytest.fixture()
def env(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_local = sessionmaker(bind=engine, autoflush=False)  # as app.db.base configures it

    def override_get_db():
        db = session_local()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    for name, filename in [
        ("PINATA_CSV", "no_pinata.csv"),
        ("QUICKBOOKS_CUSTOMERS_XLS", "no_customers.xls"),
        ("SPONSOR_ROUTE_SHEET", "no_sheet.xlsx"),
        ("GEOCODE_CACHE_CSV", "geocode_cache.csv"),
    ]:
        monkeypatch.setattr(import_mobisoft, name, tmp_path / filename)
    (tmp_path / "no_pinata.csv").write_text("LOCATION_NAME,ADDRESS\n", encoding="utf-8")
    yield {"client": TestClient(app), "db": session_local}
    app.dependency_overrides.clear()


def _body(content: bytes, filename: str = "surveys.csv") -> dict:
    return {"filename": filename, "content_base64": base64.b64encode(content).decode()}


FIXTURE_BODY = _body(FIXTURE.read_bytes())


def _count(env, model) -> int:
    db = env["db"]()
    try:
        return db.query(model).count()
    finally:
        db.close()


def test_a_preview_shows_what_the_file_would_change_and_saves_nothing(env):
    res = env["client"].post("/api/imports/mobisoft/preview", json=FIXTURE_BODY)

    assert res.status_code == 200
    body = res.json()
    assert (body["rows_in_file"], body["rows_used"], body["rows_left_out"]) == (12, 8, 4)
    assert (body["surveys_new"], body["surveys_unchanged"], body["surveys_changed"]) == (7, 0, 0)
    assert (body["visits_added"], body["calls_added"], body["new_accounts"]) == (5, 1, 5)
    assert body["already_imported_at"] is None
    assert [(p["line"], p["severity"]) for p in body["problems"]] == [
        (9, "error"), (10, "error"), (12, "error"), (13, "error"), (14, "note"),
    ]
    for model in (ImportBatch, SourceRow, Visit, Rep):
        assert _count(env, model) == 0
    assert env["client"].get("/api/imports").json() == []


def test_applying_saves_the_import_and_its_history(env):
    res = env["client"].post("/api/imports/mobisoft/apply", json=FIXTURE_BODY)

    assert res.status_code == 200
    body = res.json()
    assert (body["surveys_new"], body["visits_added"], body["calls_added"]) == (7, 5, 1)
    assert _count(env, Visit) == 5
    (batch,) = env["client"].get("/api/imports").json()
    assert (batch["id"], batch["filename"], batch["surveys_new"]) == (body["batch_id"], "surveys.csv", 7)

    problems = env["client"].get(f"/api/imports/{batch['id']}/problems").json()
    assert [p["line"] for p in problems] == [9, 10, 12, 13, 14]
    assert problems[0]["raw_cells"]["InvocieAmount"] == "4082026"  # the row as the file had it


def test_the_same_file_twice_is_refused_and_the_preview_says_so(env):
    client = env["client"]
    client.post("/api/imports/mobisoft/apply", json=FIXTURE_BODY)

    preview = client.post("/api/imports/mobisoft/preview", json=FIXTURE_BODY).json()
    res = client.post("/api/imports/mobisoft/apply", json=FIXTURE_BODY)

    assert preview["already_imported_at"] is not None
    assert (preview["surveys_new"], preview["surveys_unchanged"]) == (0, 7)
    assert res.status_code == 409
    assert "already imported" in res.json()["detail"]
    assert len(client.get("/api/imports").json()) == 1


def test_the_same_data_as_xlsx_is_accepted_and_changes_nothing(env):
    client = env["client"]
    client.post("/api/imports/mobisoft/apply", json=FIXTURE_BODY)

    res = client.post("/api/imports/mobisoft/apply", json=_body(fixture_as_xlsx(), "surveys.xlsx"))

    assert res.status_code == 200
    assert (res.json()["surveys_unchanged"], res.json()["visits_added"]) == (7, 0)
    assert _count(env, Visit) == 5


def test_a_preview_lists_new_agent_codes_without_creating_their_reps(env):
    content = FIXTURE.read_bytes().replace(b",0003,", b",0009,")

    body = env["client"].post("/api/imports/mobisoft/preview", json=_body(content)).json()

    assert body["new_agent_codes"] == ["0009"]
    assert _count(env, Rep) == 0


@pytest.mark.parametrize(
    ("body", "status", "detail"),
    [
        ({"filename": "surveys.csv", "content_base64": "not base64!"}, 422, "base64"),
        (_body(b"some text", "surveys.txt"), 422, "Unsupported file type"),
        (_body(b"CustCode,DocDate\n1,01022026\n"), 422, "Missing required column"),
        (_body(b""), 422, "empty"),
    ],
)
def test_a_file_that_cannot_be_read_is_refused_with_the_reason(env, body, status, detail):
    for action in ("preview", "apply"):
        res = env["client"].post(f"/api/imports/mobisoft/{action}", json=body)
        assert res.status_code == status
        assert detail in res.json()["detail"]
    assert _count(env, ImportBatch) == 0


def test_a_file_over_the_size_limit_is_refused(env, monkeypatch):
    monkeypatch.setattr(imports_route, "MAX_UPLOAD_BYTES", 100)

    res = env["client"].post("/api/imports/mobisoft/preview", json=FIXTURE_BODY)

    assert res.status_code == 413


def test_only_one_import_runs_at_a_time(env):
    assert mobisoft_upload._import_lock.acquire(blocking=False)
    try:
        res = env["client"].post("/api/imports/mobisoft/apply", json=FIXTURE_BODY)
    finally:
        mobisoft_upload._import_lock.release()

    assert res.status_code == 409
    assert "Another import is running" in res.json()["detail"]
    assert _count(env, ImportBatch) == 0


def test_an_apply_that_fails_part_way_saves_nothing(env, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(import_mobisoft, "record_contacts", fail)

    with pytest.raises(RuntimeError):
        env["client"].post("/api/imports/mobisoft/apply", json=FIXTURE_BODY)

    for model in (ImportBatch, SourceRow, Rep):
        assert _count(env, model) == 0
    assert mobisoft_upload._import_lock.acquire(blocking=False)  # the lock was released
    mobisoft_upload._import_lock.release()


def test_problems_of_an_unknown_import_is_a_404(env):
    assert env["client"].get("/api/imports/999/problems").status_code == 404


def test_changed_and_missing_surveys_are_listed_with_what_changed(env):
    client = env["client"]
    client.post("/api/imports/mobisoft/apply", json=FIXTURE_BODY)
    lines = FIXTURE.read_text(encoding="utf-8").splitlines(keepends=True)
    edited = [
        line.replace("0101,03162026,5003", "0101,03172026,5003").replace(",9003,03032026,120.00,", ",9003,03032026,125.00,")
        for line in lines
        if ",5010," not in line  # survey 5010 left out of the new export
    ]
    client.post("/api/imports/mobisoft/apply", json=_body("".join(edited).encode()))

    changed = client.get("/api/imports/mobisoft/surveys", params={"status": "changed"}).json()
    missing = client.get("/api/imports/mobisoft/surveys", params={"status": "missing"}).json()

    assert [(s["survey_id"], s["changes"]) for s in changed] == [
        ("5004", ["invoice 9003 amount: 120.0 -> 125.0"]),  # oldest visit first
        ("5003", ["date: 2026-03-16 -> 2026-03-17"]),
    ]
    assert [(s["survey_id"], s["customer"], s["changes"]) for s in missing] == [("5010", "Synthetic Spirits, Inc.", [])]
    assert _count(env, Visit) == 5  # held for review, not applied
    assert client.get("/api/imports/mobisoft/surveys", params={"status": "active"}).status_code == 422


def test_describe_changes_names_added_removed_and_edited_invoices():
    def survey(*lines, **fields):
        return {"cust_code": "1", "cust_name": "A", "agent_code": "0001", "visit_date": "2026-03-02", **fields,
                "lines": [{"invoice_no": no, "invoice_amount": amount, "incentives": tags} for no, amount, tags in lines]}

    assert mobisoft_upload.describe_changes(
        survey(("9001", 50.0, []), ("9002", 20.0, [])),
        survey(("9001", 50.0, ["New POD"]), ("9003", 30.0, []), agent_code="0002"),
    ) == [
        "agent code: 0001 -> 0002",
        "invoice 9001 tags: [] -> ['New POD']",
        "invoice 9002 removed",
        "invoice 9003 added (30.0)",
    ]
    assert mobisoft_upload.describe_changes(survey((None, 0.0, [])), survey(("9001", 40.0, []))) == [
        "no order removed",
        "invoice 9001 added (40.0)",
    ]


def test_an_upload_works_on_a_server_with_none_of_the_other_source_files(env, monkeypatch, tmp_path):
    """A deployed server gets uploads but has no data/raw folder: no Piñata,
    QuickBooks or route-sheet files, and no folder for the geocode cache."""
    missing = tmp_path / "no_data_raw"
    for name in ("PINATA_CSV", "QUICKBOOKS_CUSTOMERS_XLS", "SPONSOR_ROUTE_SHEET"):
        monkeypatch.setattr(import_mobisoft, name, missing / "file")
    monkeypatch.setattr(import_mobisoft, "GEOCODE_CACHE_CSV", missing / "geocode_cache.csv")

    assert env["client"].post("/api/imports/mobisoft/preview", json=FIXTURE_BODY).status_code == 200
    res = env["client"].post("/api/imports/mobisoft/apply", json=FIXTURE_BODY)

    assert res.status_code == 200
    assert _count(env, Visit) == 5

