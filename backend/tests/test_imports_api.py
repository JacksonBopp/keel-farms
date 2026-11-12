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
from app.db.models import Account, Call, ImportBatch, Rep, SourceRow, Visit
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


def test_applying_returns_the_review_list(env):
    """S-1.7 / S-1.8 (TC-1.7.1, TC-1.8.1): after an upload, every account
    with no QuickBooks match is listed and left unmerged, and every
    account with no map location is listed with the reason No location."""
    body = env["client"].post("/api/imports/mobisoft/apply", json=FIXTURE_BODY).json()

    db = env["db"]()
    try:
        accounts = db.query(Account).all()
    finally:
        db.close()
    reasons = {(i["account_name"], i["reason"]) for i in body["review_items"]}
    unmatched = {a.name for a in accounts if a.quickbooks_name is None}
    assert unmatched, "the fixture has no QuickBooks file, so nothing can match"
    assert {name for name, reason in reasons if reason == "No match"} == unmatched
    assert {name for name, reason in reasons if reason == "No location"} == {
        a.name for a in accounts if a.latitude is None
    }
    assert all(i["detail"] for i in body["review_items"])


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



# Edits to the synthetic export, as Mobisoft might make them later.
AMOUNT_EDIT = (",9003,03032026,120.00,", ",9003,03032026,125.00,")  # survey 5004
DATE_EDIT = ("0101,03162026,5003", "0101,03172026,5003")  # the only survey on 16 Mar
CALL_TO_VISIT = ("Synthetic Market,Activity Log,0,No,,0,,0,,Call", "Synthetic Market,Activity Log,0,No,,0,,0,,On Site")
NEW_CUSTOMER = ("0104,04012026,5008,0001,Synthetic Grill", "0199,04012026,5008,0001,Synthetic Diner")


def _import_with(env, *edits) -> None:
    text = FIXTURE.read_text(encoding="utf-8")
    for old, new in edits:
        assert old in text
        text = text.replace(old, new)
    res = env["client"].post("/api/imports/mobisoft/apply", json=_body(text.encode()))
    assert res.status_code == 200, res.text


def _visits(env) -> dict[tuple[str, str], float]:
    db = env["db"]()
    try:
        return {(v.account.name, v.visit_date.isoformat()): v.sale_amount for v in db.query(Visit).all()}
    finally:
        db.close()


def _surveys(env, status) -> list[str]:
    return [s["survey_id"] for s in env["client"].get("/api/imports/mobisoft/surveys", params={"status": status}).json()]


def test_accepting_a_changed_amount_updates_the_visit(env):
    _import_with(env)
    _import_with(env, AMOUNT_EDIT)
    assert _visits(env)[("Synthetic Tavern", "2026-03-03")] == 200.0  # $80 + $120, held until accepted

    res = env["client"].post("/api/imports/mobisoft/surveys/5004/accept")

    assert res.json()["effects"] == ["visit on 2026-03-03 updated"]
    assert _visits(env)[("Synthetic Tavern", "2026-03-03")] == 205.0  # $80 + the accepted $125
    assert _surveys(env, "changed") == []


def test_accepting_a_new_date_moves_the_visit(env):
    _import_with(env)
    _import_with(env, DATE_EDIT)

    res = env["client"].post("/api/imports/mobisoft/surveys/5003/accept")

    assert res.json()["effects"] == ["visit on 2026-03-16 removed", "visit on 2026-03-17 added"]
    visits = _visits(env)
    assert ("Synthetic Bottle Shop", "2026-03-16") not in visits
    assert visits[("Synthetic Bottle Shop", "2026-03-17")] == 0.0
    assert len(visits) == 5


def test_accepting_a_call_that_became_a_visit_moves_it_to_visits(env):
    _import_with(env)
    _import_with(env, CALL_TO_VISIT)

    res = env["client"].post("/api/imports/mobisoft/surveys/5005/accept")

    assert res.json()["effects"] == ["call removed", "visit on 2026-07-24 added"]
    assert _count(env, Call) == 0
    assert ("Synthetic Market", "2026-07-24") in _visits(env)


def test_accepting_a_new_customer_code_creates_its_account_and_moves_the_visit(env):
    _import_with(env)
    _import_with(env, NEW_CUSTOMER)

    env["client"].post("/api/imports/mobisoft/surveys/5008/accept")

    visits = _visits(env)
    assert ("Synthetic Grill", "2026-04-01") not in visits
    assert ("Synthetic Diner", "2026-04-01") in visits
    db = env["db"]()
    try:
        assert db.query(Account).filter_by(mobisoft_code="199").one().name == "Synthetic Diner"
    finally:
        db.close()


def test_a_rejected_change_is_not_asked_again_but_a_new_one_is(env):
    _import_with(env)
    _import_with(env, AMOUNT_EDIT)

    assert env["client"].post("/api/imports/mobisoft/surveys/5004/reject").status_code == 200
    assert _visits(env)[("Synthetic Tavern", "2026-03-03")] == 200.0
    assert (_surveys(env, "changed"), _surveys(env, "rejected")) == ([], ["5004"])

    _import_with(env, AMOUNT_EDIT, DATE_EDIT)  # the same declined amount, plus another edit
    assert (_surveys(env, "changed"), _surveys(env, "rejected")) == (["5003"], ["5004"])

    _import_with(env, (",9003,03032026,120.00,", ",9003,03032026,130.00,"))  # a different amount
    assert "5004" in _surveys(env, "changed")


def test_a_rejected_change_can_still_be_accepted(env):
    _import_with(env)
    _import_with(env, AMOUNT_EDIT)
    env["client"].post("/api/imports/mobisoft/surveys/5004/reject")

    env["client"].post("/api/imports/mobisoft/surveys/5004/accept")

    assert _visits(env)[("Synthetic Tavern", "2026-03-03")] == 205.0
    assert _surveys(env, "rejected") == []


def test_deciding_on_a_survey_without_a_change_is_refused(env):
    client = env["client"]
    _import_with(env)

    assert client.post("/api/imports/mobisoft/surveys/9999/accept").status_code == 404
    assert client.post("/api/imports/mobisoft/surveys/5004/accept").status_code == 409
    assert client.post("/api/imports/mobisoft/surveys/5004/reject").status_code == 409


def test_a_held_change_creates_no_account_and_rejecting_it_leaves_none(env):
    _import_with(env)
    _import_with(env, NEW_CUSTOMER)

    db = env["db"]()
    try:
        assert db.query(Account).filter_by(mobisoft_code="199").count() == 0  # held, not used
    finally:
        db.close()
    env["client"].post("/api/imports/mobisoft/surveys/5008/reject")

    assert ("Synthetic Grill", "2026-04-01") in _visits(env)
    db = env["db"]()
    try:
        assert db.query(Account).filter_by(mobisoft_code="199").count() == 0
    finally:
        db.close()


def test_a_held_change_to_a_new_agent_code_adds_its_rep_only_when_accepted(env):
    _import_with(env)
    _import_with(env, ("0102,03032026,5004,0002", "0102,03032026,5004,0009"))
    assert all(r["agent_code"] != "0009" for r in env["client"].get("/api/reps").json())

    res = env["client"].post("/api/imports/mobisoft/surveys/5004/accept")

    assert res.json()["effects"] == ["new rep 'Agent 0009' to name", "visit on 2026-03-03 updated"]
    (rep,) = [r for r in env["client"].get("/api/reps").json() if r["agent_code"] == "0009"]
    assert rep["needs_review"] is True
