"""Specification 1.1.2's measure: import the same data twice and get zero
duplicate records. Runs against small fixture CSVs (never the real
sponsor export) with the module's engine/SessionLocal/file paths
monkeypatched to an isolated temp SQLite database.
"""

import csv
import hashlib
import zlib
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import import_mobisoft
from app.db.models import (
    Account,
    AccountType,
    Call,
    ImportBatch,
    LocationSource,
    Rep,
    RepRole,
    SourceRow,
    Visit,
)
from tests.mobisoft_fixture import FIXTURE, fixture_as_xlsx

MOBISOFT_HEADER = [
    "CustCode", "DocDate", "DocNum", "ActiveAgent", "CustName", "InvoiceDocNum", "InvocieAmount", "Incentive",
]


def _write_mobisoft_csv(path: Path, rows: list[dict]) -> None:
    """Rows give CustName, ActiveAgent, DocDate, InvocieAmount and Incentive.
    The identity columns the reader requires are filled in deterministically:
    the customer code from the name, the survey number from the row's
    position, and an invoice number for any row with a sale."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=MOBISOFT_HEADER)
        writer.writeheader()
        for i, row in enumerate(rows, start=1):
            has_sale = float(row.get("InvocieAmount") or 0) > 0
            writer.writerow(
                {
                    "CustCode": str(zlib.crc32(row["CustName"].encode()) % 100_000),
                    "DocNum": str(5000 + i),
                    "InvoiceDocNum": str(9000 + i) if has_sale else "0",
                    **row,
                }
            )


def _row_problems(import_env) -> list[dict]:
    with open(import_env["tmp_path"] / "mobisoft_row_problems.csv", encoding="utf-8") as f:
        return list(csv.DictReader(f))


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
                "CustName": "Anchors Tap",
                "ActiveAgent": "0001",
                "DocDate": "01152026",
                "InvocieAmount": "100.00",
                "Incentive": "",
            },
            {
                "CustName": "Anchors Tap",
                "ActiveAgent": "0001",
                "DocDate": "01222026",
                "InvocieAmount": "0.00",
                "Incentive": "New POD",
            },
        ],
    )
    _write_empty_pinata_csv(pinata_csv)

    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    session_local = sessionmaker(bind=engine, autoflush=False)  # as app.db.base configures it

    monkeypatch.setattr(import_mobisoft, "MOBISOFT_CSV", mobisoft_csv)
    monkeypatch.setattr(import_mobisoft, "PINATA_CSV", pinata_csv)
    monkeypatch.setattr(import_mobisoft, "REVIEW_CSV_OUT", review_csv)
    monkeypatch.setattr(import_mobisoft, "DUPLICATE_REVIEW_CSV_OUT", duplicate_csv)
    monkeypatch.setattr(import_mobisoft, "MATCHING_REVIEW_CSV_OUT", tmp_path / "account_matching_review.csv")
    monkeypatch.setattr(import_mobisoft, "GEOCODE_CACHE_CSV", tmp_path / "geocode_cache.csv")
    # Never the real customer list (real sponsor data, and its addresses
    # would trigger live geocoder calls); tests that need one supply it.
    monkeypatch.setattr(import_mobisoft, "QUICKBOOKS_CUSTOMERS_XLS", tmp_path / "no_customers.xls")
    monkeypatch.setattr(import_mobisoft, "SPONSOR_ROUTE_SHEET", tmp_path / "no_sponsor_sheet.xlsx")
    monkeypatch.setattr(import_mobisoft, "REP_REVIEW_CSV_OUT", tmp_path / "rep_assignment_review.csv")
    monkeypatch.setattr(import_mobisoft, "ROW_PROBLEMS_CSV_OUT", tmp_path / "mobisoft_row_problems.csv")
    monkeypatch.setattr(import_mobisoft, "engine", engine)
    monkeypatch.setattr(import_mobisoft, "SessionLocal", session_local)

    return {
        "session_local": session_local,
        "review_csv": review_csv,
        "duplicate_csv": duplicate_csv,
        "tmp_path": tmp_path,
    }


def test_import_is_idempotent_on_a_second_run(import_env):
    import_mobisoft.import_data()
    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        assert db.query(Rep).count() == 4  # the 4 known reps, not doubled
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
                "CustName": "Anchors Tap",
                "ActiveAgent": "0001",
                "DocDate": "01152026",
                "InvocieAmount": "100.00",
                "Incentive": "",
            },
            {
                "CustName": "Anchors Tap",
                "ActiveAgent": "0001",
                "DocDate": "01222026",
                "InvocieAmount": "0.00",
                "Incentive": "New POD",
            },
            {
                "CustName": "Anchors Tap",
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
    assert _row_problems(import_env) == []


def test_import_reads_every_quirk_of_the_synthetic_export(import_env, monkeypatch):
    """The synthetic export (see tests/fixtures/README.md): bad rows are
    listed, not imported; the row with a comma in its customer name is
    realigned instead of storing its invoice date as a sale."""
    monkeypatch.setattr(import_mobisoft, "MOBISOFT_CSV", FIXTURE)

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        assert "Synthetic Spirits, Inc." in {a.name for a in db.query(Account).all()}
        visits = db.query(Visit).all()
        assert len(visits) == 5  # one per account-day; the call isn't a visit
        assert max(v.sale_amount for v in visits) == 200.0  # the tavern's two invoices, added
    finally:
        db.close()
    problems = {int(p["line"]): p["problem"] for p in _row_problems(import_env)}
    assert sorted(problems) == [9, 10, 12, 13, 14]
    assert "realigned" in problems[14]


def test_each_import_is_recorded_with_the_rows_it_left_out(import_env, monkeypatch):
    monkeypatch.setattr(import_mobisoft, "MOBISOFT_CSV", FIXTURE)

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        batch = db.query(ImportBatch).one()
        assert batch.source == "mobisoft_surveys"
        assert batch.filename == FIXTURE.name
        assert batch.file_sha256 == hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
        assert (batch.rows_in_file, batch.rows_used, batch.rows_left_out) == (12, 8, 4)
        assert (batch.visits_added, batch.visits_updated, batch.calls_added) == (5, 0, 1)
        # 8 usable rows are 7 surveys (survey 5004 carries two invoices):
        # 5 visit days -- 5001 and 5002 are one visit -- and 1 call.
        assert (batch.records_new, batch.records_unchanged, batch.records_changed, batch.records_missing) == (7, 0, 0, 0)
        assert [(p.line, p.severity) for p in batch.problems] == [
            (9, "error"), (10, "error"), (12, "error"), (13, "error"), (14, "note"),
        ]
        # The cells are kept as the file had them, so the row can be shown and fixed.
        assert batch.problems[0].raw_cells["InvocieAmount"] == "4082026"
    finally:
        db.close()


def test_a_rerun_is_recorded_as_its_own_batch(import_env):
    import_mobisoft.import_data()
    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        first, second = db.query(ImportBatch).order_by(ImportBatch.id).all()
        assert first.file_sha256 == second.file_sha256  # the same file, imported twice
        assert (first.visits_added, second.visits_added) == (2, 0)
        assert second.problems == []
    finally:
        db.close()


ANCHORS_TAP_ROWS = [
    {"CustName": "Anchors Tap", "ActiveAgent": "0001", "DocDate": "01152026", "InvocieAmount": "100.00", "Incentive": ""},
    {"CustName": "Anchors Tap", "ActiveAgent": "0001", "DocDate": "01222026", "InvocieAmount": "0.00", "Incentive": "New POD"},
]


def test_a_corrected_amount_is_held_for_review_instead_of_adding_a_second_visit(import_env):
    """Before stored rows, a corrected amount in a re-export had a new
    fingerprint, so it was imported as an extra visit next to the old one."""
    import_mobisoft.import_data()
    corrected = [{**ANCHORS_TAP_ROWS[0], "InvocieAmount": "110.00"}, ANCHORS_TAP_ROWS[1]]
    _write_mobisoft_csv(import_mobisoft.MOBISOFT_CSV, corrected)

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        assert sorted(v.sale_amount for v in db.query(Visit).all()) == [0.0, 100.0]
        batch = db.query(ImportBatch).order_by(ImportBatch.id.desc()).first()
        assert (batch.records_changed, batch.visits_added) == (1, 0)
        row = db.query(SourceRow).filter_by(status="changed").one()
        stored, pending = row.field_values["lines"][0], row.pending_field_values["lines"][0]
        assert (stored["invoice_amount"], pending["invoice_amount"]) == (100.0, 110.0)
    finally:
        db.close()


def test_a_row_dropped_from_the_export_is_flagged_and_its_visit_kept(import_env):
    import_mobisoft.import_data()
    _write_mobisoft_csv(import_mobisoft.MOBISOFT_CSV, ANCHORS_TAP_ROWS[:1])

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        assert db.query(Visit).count() == 2
        assert db.query(ImportBatch).order_by(ImportBatch.id.desc()).first().records_missing == 1
        assert db.query(SourceRow).filter_by(status="missing").count() == 1
    finally:
        db.close()


def test_the_same_data_as_csv_then_xlsx_is_unchanged(import_env, monkeypatch):
    """The raw text differs (Excel drops leading zeros), the values don't."""
    monkeypatch.setattr(import_mobisoft, "MOBISOFT_CSV", FIXTURE)
    import_mobisoft.import_data()
    xlsx = import_env["tmp_path"] / "export.xlsx"
    xlsx.write_bytes(fixture_as_xlsx())
    monkeypatch.setattr(import_mobisoft, "MOBISOFT_CSV", xlsx)

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        batch = db.query(ImportBatch).order_by(ImportBatch.id.desc()).first()
        assert (batch.records_new, batch.records_unchanged, batch.records_changed) == (0, 7, 0)
        assert batch.visits_added == 0
        assert db.query(Visit).count() == 5
    finally:
        db.close()


def test_a_survey_with_two_invoices_is_stored_as_one_record(import_env, monkeypatch):
    monkeypatch.setattr(import_mobisoft, "MOBISOFT_CSV", FIXTURE)

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        survey = db.query(SourceRow).filter_by(row_key="5004").one()
        assert [line["invoice_no"] for line in survey.field_values["lines"]] == ["9002", "9003"]
        assert len(survey.raw_cells) == 2  # one entry per file row
        assert db.query(SourceRow).count() == 7
    finally:
        db.close()


def test_an_edited_invoice_number_is_a_change_not_a_new_survey(import_env):
    """Keyed by survey, an edited invoice number is held for review instead
    of looking like one survey deleted and another added."""
    _write_mobisoft_csv(import_mobisoft.MOBISOFT_CSV, [{**ANCHORS_TAP_ROWS[0], "InvoiceDocNum": "9001"}])
    import_mobisoft.import_data()
    _write_mobisoft_csv(import_mobisoft.MOBISOFT_CSV, [{**ANCHORS_TAP_ROWS[0], "InvoiceDocNum": "9101"}])

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        batch = db.query(ImportBatch).order_by(ImportBatch.id.desc()).first()
        counts = (batch.records_new, batch.records_changed, batch.records_missing, batch.visits_added)
        assert counts == (0, 1, 0, 0)
        assert db.query(Visit).count() == 1
    finally:
        db.close()


def test_a_survey_whose_rows_disagree_is_left_out(import_env):
    _write_mobisoft_csv(
        import_mobisoft.MOBISOFT_CSV,
        [
            {**ANCHORS_TAP_ROWS[0], "DocNum": "7000"},
            {**ANCHORS_TAP_ROWS[1], "DocNum": "7000"},  # same survey, different date
        ],
    )

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        assert db.query(Visit).count() == 0
        assert db.query(SourceRow).count() == 0
    finally:
        db.close()
    problems = _row_problems(import_env)
    assert [p["severity"] for p in problems] == ["error", "error"]
    assert "disagree on customer, date or rep" in problems[0]["problem"]


def test_a_survey_whose_row_became_unreadable_is_not_flagged_missing(import_env):
    import_mobisoft.import_data()
    _write_mobisoft_csv(import_mobisoft.MOBISOFT_CSV, [ANCHORS_TAP_ROWS[0], {**ANCHORS_TAP_ROWS[1], "DocDate": "13012026"}])

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        assert db.query(ImportBatch).order_by(ImportBatch.id.desc()).first().records_missing == 0
        assert db.query(SourceRow).filter_by(status="missing").count() == 0
    finally:
        db.close()


def test_import_accepts_the_xlsx_export(import_env, monkeypatch):
    xlsx = import_env["tmp_path"] / "export.xlsx"
    xlsx.write_bytes(fixture_as_xlsx())  # dates and codes lose their leading zeros
    monkeypatch.setattr(import_mobisoft, "MOBISOFT_CSV", xlsx)

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        assert db.query(Visit).count() == 5
    finally:
        db.close()


def _visits_by_account(import_env) -> dict[str, list[Visit]]:
    db = import_env["session_local"]()
    visits: dict[str, list[Visit]] = {}
    for v in db.query(Visit).order_by(Visit.visit_date).all():
        visits.setdefault(v.account.name, []).append(v)
    db.close()
    return visits


def test_surveys_filed_on_one_visit_become_one_visit_with_its_invoices_added(import_env, monkeypatch):
    monkeypatch.setattr(import_mobisoft, "MOBISOFT_CSV", FIXTURE)

    import_mobisoft.import_data()

    visits = _visits_by_account(import_env)
    # Surveys 5001 and 5002 re-file invoice 9001 on the same day: one visit,
    # the order counted once; New POD is on one of them.
    shop = visits["Synthetic Bottle Shop"]
    assert [(v.visit_date.isoformat(), v.sale_amount, v.is_new_pod) for v in shop] == [
        ("2026-03-02", 150.0, True), ("2026-03-16", 0.0, False),
    ]
    # Survey 5004 carries invoices 9002 ($80) and 9003 ($120), both from one
    # rep: separate orders, added up, and the visit is flagged as having
    # several invoices.
    (tavern,) = visits["Synthetic Tavern"]
    assert (tavern.sale_amount, tavern.several_invoices) == (200.0, True)
    assert not any(v.several_invoices for name, vs in visits.items() if name != "Synthetic Tavern" for v in vs)


def test_the_max_rule_keeps_only_a_days_largest_invoice(import_env, monkeypatch):
    monkeypatch.setattr(import_mobisoft, "MOBISOFT_CSV", FIXTURE)
    monkeypatch.setattr(import_mobisoft, "same_day_invoice_rule", lambda: "max")

    import_mobisoft.import_data()

    assert _visits_by_account(import_env)["Synthetic Tavern"][0].sale_amount == 120.0
    assert _visits_by_account(import_env)["Synthetic Bottle Shop"][0].sale_amount == 150.0  # 9001 once


def test_a_call_is_stored_as_a_call_not_a_visit(import_env, monkeypatch):
    monkeypatch.setattr(import_mobisoft, "MOBISOFT_CSV", FIXTURE)

    import_mobisoft.import_data()

    assert "Synthetic Market" not in _visits_by_account(import_env)
    db = import_env["session_local"]()
    try:
        (call,) = db.query(Call).all()
        assert (call.account.name, call.call_date.isoformat(), call.survey_id) == ("Synthetic Market", "2026-07-24", "5005")
        assert call.rep.agent_code == "0003"
    finally:
        db.close()


def test_a_new_survey_on_a_day_that_already_has_a_visit_updates_that_visit(import_env):
    import_mobisoft.import_data()
    refiled = {"CustName": "Anchors Tap", "ActiveAgent": "0001", "DocDate": "01152026", "InvocieAmount": "130.00", "Incentive": ""}
    _write_mobisoft_csv(import_mobisoft.MOBISOFT_CSV, [*ANCHORS_TAP_ROWS, refiled])

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        batch = db.query(ImportBatch).order_by(ImportBatch.id.desc()).first()
        assert (batch.records_new, batch.visits_added, batch.visits_updated) == (1, 0, 1)
        assert [(v.visit_date.isoformat(), v.sale_amount) for v in db.query(Visit).order_by(Visit.visit_date)] == [
            ("2026-01-15", 230.0), ("2026-01-22", 0.0),  # $100 + the new $130 invoice
        ]
        assert db.query(Visit).filter_by(several_invoices=True).count() == 1  # 9001 and 9003 that day
    finally:
        db.close()


def _survey(survey_id, agent_code, *lines):
    return {
        "survey_id": survey_id,
        "agent_code": agent_code,
        "lines": [
            {"invoice_no": no, "invoice_amount": amount, "contact_type": "visit", "incentives": []}
            for no, amount in lines
        ],
    }


def test_sum_adds_one_reps_invoices_but_not_two_reps_filing_the_same_order():
    # One rep, two invoices: two orders.
    one_rep = import_mobisoft.combine_day([_survey("1", "0001", ("901", 734.82), ("902", 127.68))], "sum")
    assert one_rep.sale_amount == 862.5
    # Two reps filing the same day under different invoice numbers: most
    # likely one order logged twice, so the larger rep total counts, not
    # both. (In the 2026 export two reps on one day always shared invoice
    # numbers, which count once anyway -- this is a safeguard.)
    two_reps = import_mobisoft.combine_day(
        [_survey("1", "0002", ("2000197", 71.92)), _survey("2", "0004", ("4000016", 71.92), ("4000017", 71.92))],
        "sum",
    )
    assert two_reps.sale_amount == 143.84
    # The same invoice numbers on both reps' surveys: counted once.
    shared = import_mobisoft.combine_day(
        [_survey("1", "0002", ("2000197", 71.92)), _survey("2", "0004", ("2000197", 71.92))], "sum"
    )
    assert shared.sale_amount == 71.92


def test_a_day_with_two_reps_goes_to_the_rep_who_took_the_largest_order():
    day = import_mobisoft.combine_day(
        [_survey("1", "0001", (None, 0.0)), _survey("2", "0001", (None, 0.0)), _survey("3", "0003", ("9", 40.0))],
        "max",
    )
    assert (day.agent_code, day.sale_amount, day.several_invoices) == ("0003", 40.0, False)


def test_a_day_with_two_reps_and_no_order_goes_to_who_filed_more():
    surveys = [_survey("1", "0003", (None, 0.0)), _survey("2", "0002", (None, 0.0)), _survey("3", "0003", (None, 0.0))]
    assert import_mobisoft.combine_day(surveys, "max", assigned_code="0002").agent_code == "0003"


def test_two_reps_filing_the_same_order_credits_the_accounts_assigned_rep():
    surveys = [_survey("1", "0002", ("9", 80.0)), _survey("2", "0004", ("9", 80.0))]

    assert import_mobisoft.combine_day(surveys, "max", assigned_code="0004").agent_code == "0004"
    assert import_mobisoft.combine_day(surveys, "max", assigned_code="0002").agent_code == "0002"
    # Neither is the assigned rep: the lower agent code.
    assert import_mobisoft.combine_day(surveys, "max", assigned_code="0001").agent_code == "0002"
    assert import_mobisoft.combine_day(surveys, "max").agent_code == "0002"


def test_a_ride_along_visit_is_one_visit_credited_to_the_accounts_rep(import_env):
    """Agent 0003 owns the account (most of its surveys); on one day 0001
    rode along and both filed the same invoice."""
    usual = {"CustName": "Ride Along Bar", "ActiveAgent": "0003", "InvocieAmount": "0", "Incentive": ""}
    together = {"CustName": "Ride Along Bar", "DocDate": "03042026", "InvoiceDocNum": "7777", "InvocieAmount": "50", "Incentive": ""}
    _write_mobisoft_csv(
        import_mobisoft.MOBISOFT_CSV,
        [
            {**usual, "DocDate": "02032026"},
            {**usual, "DocDate": "02172026"},
            {**together, "ActiveAgent": "0001"},
            {**together, "ActiveAgent": "0003"},
        ],
    )

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        visit = db.query(Visit).filter_by(sale_amount=50.0).one()
        assert (visit.rep.agent_code, visit.several_invoices) == ("0003", False)
        assert db.query(Visit).count() == 3
    finally:
        db.close()


def test_an_unknown_same_day_rule_is_refused(tmp_path):
    config = tmp_path / "surveys.json"
    config.write_text('{"same_day_invoices": "average"}', encoding="utf-8")

    with pytest.raises(ValueError, match="same_day_invoices"):
        import_mobisoft.same_day_invoice_rule(config)
    assert import_mobisoft.same_day_invoice_rule() == "sum"


NEW_AGENT_ROWS = [
    {"CustName": "New Rep Bar", "ActiveAgent": "0009", "DocDate": "01152026", "InvocieAmount": "50", "Incentive": ""},
    {"CustName": "New Rep Bar", "ActiveAgent": "0009", "DocDate": "01292026", "InvocieAmount": "0", "Incentive": ""},
]


def test_an_unknown_agent_code_gets_a_placeholder_rep_and_its_visits_are_imported(import_env):
    _write_mobisoft_csv(import_mobisoft.MOBISOFT_CSV, NEW_AGENT_ROWS)

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        rep = db.query(Rep).filter_by(agent_code="0009").one()
        assert (rep.name, rep.role, rep.needs_review, rep.is_active) == ("Agent 0009", None, True, True)
        assert db.query(Account).one().rep is rep
        assert [v.rep for v in db.query(Visit).all()] == [rep, rep]
        batch = db.query(ImportBatch).one()
        assert batch.rows_left_out == 0
        assert [(p.line, p.severity) for p in batch.problems] == [(2, "note")]
    finally:
        db.close()
    assert "New agent code 0009" in _row_problems(import_env)[0]["problem"]


def test_a_placeholder_rep_is_created_once(import_env):
    _write_mobisoft_csv(import_mobisoft.MOBISOFT_CSV, NEW_AGENT_ROWS)

    import_mobisoft.import_data()
    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        assert db.query(Rep).filter_by(name="Agent 0009").count() == 1
        assert db.query(ImportBatch).order_by(ImportBatch.id.desc()).first().problems == []
    finally:
        db.close()


def test_naming_a_placeholder_rep_shows_on_its_visits_and_survives_the_next_import(import_env):
    _write_mobisoft_csv(import_mobisoft.MOBISOFT_CSV, NEW_AGENT_ROWS)
    import_mobisoft.import_data()
    db = import_env["session_local"]()
    rep = db.query(Rep).filter_by(agent_code="0009").one()
    rep.name, rep.role, rep.needs_review = "Dana", RepRole.ROUTE_PEDAL, False
    db.commit()
    db.close()

    _write_mobisoft_csv(
        import_mobisoft.MOBISOFT_CSV,
        [*NEW_AGENT_ROWS, {"CustName": "New Rep Bar", "ActiveAgent": "0009", "DocDate": "02122026", "InvocieAmount": "75", "Incentive": ""}],
    )
    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        assert {v.rep.name for v in db.query(Visit).all()} == {"Dana"}
        assert db.query(Visit).count() == 3
        assert db.query(Rep).filter_by(needs_review=True).count() == 0
    finally:
        db.close()


def _account_names(import_env) -> dict[str | None, str]:
    db = import_env["session_local"]()
    names = {a.mobisoft_code: a.name for a in db.query(Account).all()}
    db.close()
    return names


def test_a_customer_re_spelled_in_mobisoft_stays_one_account_named_as_it_is_now(import_env):
    _write_mobisoft_csv(
        import_mobisoft.MOBISOFT_CSV,
        [
            {"CustCode": "777", "CustName": "Corner Liquors", "ActiveAgent": "0001", "DocDate": "05182026", "InvocieAmount": "0", "Incentive": ""},
            {"CustCode": "777", "CustName": "Corner Liquor", "ActiveAgent": "0001", "DocDate": "07232026", "InvocieAmount": "0", "Incentive": ""},
        ],
    )

    import_mobisoft.import_data()

    assert _account_names(import_env) == {"777": "Corner Liquor"}  # the latest survey's spelling
    db = import_env["session_local"]()
    try:
        assert db.query(Visit).count() == 2
        assert db.query(ImportBatch).one().problems == []
    finally:
        db.close()


def test_a_later_spelling_change_keeps_the_accounts_name_and_adds_a_note(import_env):
    import_mobisoft.import_data()
    renamed = [{**row, "CustCode": str(zlib.crc32(b"Anchors Tap") % 100_000)} for row in ANCHORS_TAP_ROWS]
    renamed.append({**renamed[0], "CustName": "Anchors Tap & Grill", "DocDate": "02052026"})
    _write_mobisoft_csv(import_mobisoft.MOBISOFT_CSV, renamed)

    import_mobisoft.import_data()

    assert list(_account_names(import_env).values()) == ["Anchors Tap"]
    db = import_env["session_local"]()
    try:
        assert db.query(Visit).count() == 3
        (note,) = db.query(ImportBatch).order_by(ImportBatch.id.desc()).first().problems
        assert note.severity == "note"
        assert "now spelled 'Anchors Tap & Grill'" in note.message
    finally:
        db.close()


def test_an_account_added_by_hand_gets_the_code_instead_of_a_duplicate(import_env):
    from app.db.base import Base

    session_local = import_env["session_local"]
    Base.metadata.create_all(session_local.kw["bind"])
    db = session_local()
    rep = Rep(name="Someone", role=RepRole.ROUTE_PEDAL)
    db.add(Account(name="Anchors Tap", account_type=AccountType.BAR, city="Tampa", rep=rep))
    db.commit()
    db.close()

    import_mobisoft.import_data()

    db = session_local()
    try:
        (account,) = db.query(Account).all()
        assert account.mobisoft_code == str(zlib.crc32(b"Anchors Tap") % 100_000)
        assert account.rep.name == "Someone"  # an existing account keeps its rep
        assert len(account.visits) == 2
    finally:
        db.close()


def test_two_customer_codes_with_one_name_stay_two_accounts_and_are_noted(import_env):
    _write_mobisoft_csv(
        import_mobisoft.MOBISOFT_CSV,
        [
            {"CustCode": "501", "CustName": "Publix", "ActiveAgent": "0001", "DocDate": "05182026", "InvocieAmount": "0", "Incentive": ""},
            {"CustCode": "502", "CustName": "Publix", "ActiveAgent": "0001", "DocDate": "05182026", "InvocieAmount": "0", "Incentive": ""},
        ],
    )

    import_mobisoft.import_data()

    assert _account_names(import_env) == {"501": "Publix", "502": "Publix"}
    db = import_env["session_local"]()
    try:
        (note,) = db.query(ImportBatch).one().problems
        assert "502 has the same name as another customer code" in note.message
        assert db.query(Visit).count() == 2
    finally:
        db.close()


def test_find_fuzzy_duplicate_pairs_flags_similar_names_of_the_same_type():
    accounts = [
        Account(name="Publix #4417", account_type=AccountType.GROCERY, city="Lakeland", rep_id=1),
        Account(name="Publix4417", account_type=AccountType.GROCERY, city="Lakeland", rep_id=1),
        Account(name="Publix #4418", account_type=AccountType.GROCERY, city="Lakeland", rep_id=1),
    ]

    pairs = import_mobisoft.find_fuzzy_duplicate_pairs(accounts)

    names = {(a, b) for a, b, ratio in pairs}
    assert ("Publix #4417", "Publix4417") in names
    assert next(ratio for a, b, ratio in pairs if (a, b) == ("Publix #4417", "Publix4417")) == 1.0
    # Different store number -- must NOT be flagged as a likely duplicate
    # of #1681, even though the names are otherwise very similar.
    assert ("Publix #4417", "Publix #4418") not in names
    assert ("Publix4417", "Publix #4418") not in names


def test_find_fuzzy_duplicate_pairs_ignores_different_account_types():
    accounts = [
        Account(name="The Tap Room", account_type=AccountType.BAR, city="Dover", rep_id=1),
        Account(name="The Tap Room", account_type=AccountType.RESTAURANT, city="Dover", rep_id=1),
    ]

    pairs = import_mobisoft.find_fuzzy_duplicate_pairs(accounts)

    assert pairs == []


def test_the_known_reps_are_created_keyed_by_agent_code(import_env):
    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        reps = {rep.agent_code: rep for rep in db.query(Rep).all()}
        assert {code: rep.name for code, rep in reps.items()} == {
            "0001": "Avery", "0002": "Blake", "0003": "Casey", "0004": "Former rep (0004)",
        }
        assert [code for code, rep in reps.items() if not rep.is_active] == ["0004"]
        assert not any(rep.needs_review for rep in reps.values())
    finally:
        db.close()


def test_with_no_local_rep_list_each_code_gets_a_placeholder_for_a_manager_to_name(import_env, monkeypatch):
    """S-N1.1: rep names aren't in the code. Without the local list (the
    public repository, the demo) a new code is "Agent 0001" until named."""
    monkeypatch.setattr(import_mobisoft, "KNOWN_REPS_JSON", import_env["tmp_path"] / "no_known_reps.json")

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        (rep,) = db.query(Rep).all()
        assert (rep.agent_code, rep.name, rep.role, rep.needs_review) == ("0001", "Agent 0001", None, True)
    finally:
        db.close()


def test_the_local_rep_list_is_read_with_codes_padded_and_roles_optional(tmp_path):
    path = tmp_path / "known_reps.json"
    path.write_text('{"7": {"name": "Robin", "role": null}, "0008": {"name": "Sky", "role": "route_pedal", "is_active": false}}')

    known = import_mobisoft.load_known_reps(path)

    assert known == {
        "0007": import_mobisoft.KnownRep("Robin", None),
        "0008": import_mobisoft.KnownRep("Sky", RepRole.ROUTE_PEDAL, is_active=False),
    }
    assert import_mobisoft.load_known_reps(tmp_path / "missing.json") == {}


def test_a_managers_changes_to_a_rep_are_not_overwritten_by_the_next_import(import_env):
    import_mobisoft.import_data()
    db = import_env["session_local"]()
    avery = db.query(Rep).filter_by(agent_code="0001").one()
    avery.name, avery.role = "Avery R.", RepRole.ROUTE_PEDAL
    db.commit()
    db.close()

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        rep = db.query(Rep).filter_by(agent_code="0001").one()
        assert (rep.name, rep.role) == ("Avery R.", RepRole.ROUTE_PEDAL)
        assert db.query(Rep).count() == 4
    finally:
        db.close()


def test_a_rep_already_in_the_database_without_a_code_gets_it_not_a_duplicate(import_env):
    """The route-sheet import creates reps by name, with no agent code."""
    from app.db.base import Base

    session_local = import_env["session_local"]
    Base.metadata.create_all(session_local.kw["bind"])
    db = session_local()
    existing = Rep(name="Blake", role=RepRole.ROUTE_PEDAL)
    db.add(existing)
    db.commit()
    existing_id = existing.id
    db.close()

    import_mobisoft.import_data()

    db = session_local()
    try:
        assert db.query(Rep).count() == 4
        assert db.get(Rep, existing_id).agent_code == "0002"
    finally:
        db.close()


def _fake_quickbooks(monkeypatch, customer):
    from app.services.account_matching import NameIndex

    monkeypatch.setattr(
        import_mobisoft,
        "load_quickbooks_customers",
        lambda path: ({customer.name: customer}, NameIndex([(customer.name, customer.name)])),
    )


def test_quickbooks_address_places_an_account_on_the_map(import_env, monkeypatch):
    customer = import_mobisoft.QuickBooksCustomer(
        name="Anchor's Tap",
        street="123 Main St",
        city="Plant City",
        state="FL",
        zip_code="33563",
        customer_type="Independent",
    )
    _fake_quickbooks(monkeypatch, customer)
    # Pre-seeded so the test never reaches the real geocoder.
    query = import_mobisoft.address_queries("123 Main St", "Plant City", "FL", "33563")[0]
    with open(import_env["tmp_path"] / "geocode_cache.csv", "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([["query", "lat", "lon"], [query, "28.01", "-82.12"]])

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        account = db.query(Account).one()
        assert account.quickbooks_name == "Anchor's Tap"  # matched despite the apostrophe
        assert account.street_address == "123 Main St"
        assert account.zip_code == "33563"
        assert account.city == "Plant City"
        assert (account.latitude, account.longitude) == (28.01, -82.12)
    finally:
        db.close()


def test_a_location_a_manager_set_is_kept_by_later_imports(import_env, monkeypatch):
    # S-1.8: once a manager has typed the address or dropped the pin, the
    # QuickBooks copy doesn't replace it.
    customer = import_mobisoft.QuickBooksCustomer(
        name="Anchors Tap", street="123 Main St", city="Plant City", state="FL", zip_code="33563", customer_type=""
    )
    _fake_quickbooks(monkeypatch, customer)
    query = import_mobisoft.address_queries("123 Main St", "Plant City", "FL", "33563")[0]
    with open(import_env["tmp_path"] / "geocode_cache.csv", "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([["query", "lat", "lon"], [query, "28.01", "-82.12"]])
    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        account = db.query(Account).one()
        assert account.location_source == LocationSource.GEOCODED
        account.street_address, account.city, account.zip_code = "9 Back Rd", "Dover", "33527"
        account.latitude, account.longitude = 27.99, -82.22
        account.location_source = LocationSource.MANAGER
        db.commit()
    finally:
        db.close()

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        account = db.query(Account).one()
        assert (account.street_address, account.city, account.zip_code) == ("9 Back Rd", "Dover", "33527")
        assert (account.latitude, account.longitude) == (27.99, -82.22)
        assert account.quickbooks_name == "Anchors Tap"  # still linked to its customer
    finally:
        db.close()


def test_accounts_with_no_pin_are_listed_with_the_reason_no_location(import_env, monkeypatch):
    customer = import_mobisoft.QuickBooksCustomer(
        name="Anchors Tap", street="123 Main St", city="Plant City", state="FL", zip_code="33563", customer_type=""
    )
    _fake_quickbooks(monkeypatch, customer)
    # Every geocoder misses (cached as "not found"), so no live call is made.
    queries = import_mobisoft.address_queries("123 Main St", "Plant City", "FL", "33563")
    business = import_mobisoft.business_query("Anchors Tap", "123 Main St", "Plant City", "FL", "33563")
    rows = [[q, "", ""] for q in queries + [business]] + [["census|" + q, "", ""] for q in queries + [business]]
    rows.append(["osmname|Anchors Tap, Plant City, FL|123 Main St|33563", "", ""])
    with open(import_env["tmp_path"] / "geocode_cache.csv", "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([["query", "lat", "lon"], *rows])

    import_mobisoft.import_data()

    with open(import_env["tmp_path"] / "geocoding_review.csv", encoding="utf-8") as f:
        review = list(csv.DictReader(f))
    assert [(r["account_name"], r["note"].split(":")[0]) for r in review] == [("Anchors Tap", "No location")]


def test_quickbooks_customer_type_overrides_keyword_guess_for_chains(import_env, monkeypatch):
    customer = import_mobisoft.QuickBooksCustomer(
        name="Anchors Tap", street="", city="", state="", zip_code="", customer_type="Total Wine DSD"
    )
    _fake_quickbooks(monkeypatch, customer)

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        assert db.query(Account).one().account_type == AccountType.LIQUOR_STORE
    finally:
        db.close()


def test_unmatched_accounts_are_listed_for_review(import_env):
    import_mobisoft.import_data()

    with open(import_env["tmp_path"] / "account_matching_review.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [r["account_name"] for r in rows] == ["Anchors Tap"]
    assert rows[0]["match_type"] == "none"


def test_address_queries_try_a_cleaned_variant_without_unit_numbers():
    queries = import_mobisoft.address_queries("5120-1 Ridge Rd Suite 4", "New Port Richey", "FL", "34654")

    assert queries == [
        "5120-1 Ridge Rd Suite 4, New Port Richey, FL 34654",
        "5120 Ridge Rd, New Port Richey, FL 34654",
    ]


def test_address_queries_drop_a_second_address_line():
    queries = import_mobisoft.address_queries("450 Shore Dr, Units B & C", "Indian Rocks Beach", "FL", "33785")

    assert queries[-1] == "450 Shore Dr, Indian Rocks Beach, FL 33785"


def _fake_geocoders(nominatim_results, census_matches):
    import httpx

    calls = []

    def handler(request):
        calls.append(request.url.host)
        if "openstreetmap" in request.url.host:
            return httpx.Response(200, json=nominatim_results)
        return httpx.Response(200, json={"result": {"addressMatches": census_matches}})

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


def test_geocoder_falls_back_to_census_when_openstreetmap_misses(tmp_path, monkeypatch):
    monkeypatch.setattr(import_mobisoft.time, "sleep", lambda _: None)
    client, calls = _fake_geocoders([], [{"coordinates": {"x": -82.17, "y": 28.05}}])
    cache = import_mobisoft.GeocodeCache(tmp_path / "cache.csv")

    assert cache.geocode("4100 N Pine Rd, Plant City, FL 33566", client) == (28.05, -82.17)
    assert len(calls) == 2

    # Both answers are cached: a second run asks neither service again.
    cache.save()
    reloaded = import_mobisoft.GeocodeCache(tmp_path / "cache.csv")
    assert reloaded.geocode("4100 N Pine Rd, Plant City, FL 33566", client) == (28.05, -82.17)
    assert len(calls) == 2


def test_geocoder_skips_census_when_openstreetmap_finds_it(tmp_path, monkeypatch):
    monkeypatch.setattr(import_mobisoft.time, "sleep", lambda _: None)
    client, calls = _fake_geocoders([{"lat": "28.0", "lon": "-82.1"}], [])
    cache = import_mobisoft.GeocodeCache(tmp_path / "cache.csv")

    assert cache.geocode("1 Main St, Plant City, FL 33563", client) == (28.0, -82.1)
    assert calls == ["nominatim.openstreetmap.org"]


def _write_sponsor_sheet(path, rows):
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "ABCD"
    ws.append(["Account Name", "Address", "Class", "Rep", "Notes"])
    for row in rows:
        ws.append(row)
    wb.save(path)


def test_inactive_rep_accounts_move_to_the_rep_the_sponsor_sheet_names(import_env, monkeypatch):
    _write_mobisoft_csv(
        import_mobisoft.MOBISOFT_CSV,
        [
            {"CustName": "Old Route Bar", "ActiveAgent": "0004", "DocDate": "01152026", "InvocieAmount": "50", "Incentive": ""},
            {"CustName": "Unsure Bar", "ActiveAgent": "0004", "DocDate": "01152026", "InvocieAmount": "50", "Incentive": ""},
        ],
    )
    sheet = import_env["tmp_path"] / "sponsor.xlsx"
    _write_sponsor_sheet(sheet, [["Old Route Bar", "", "D", "Casey", ""], ["Unsure Bar", "", "D", "Avery??", ""]])
    monkeypatch.setattr(import_mobisoft, "SPONSOR_ROUTE_SHEET", sheet)

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        owners = {a.name: a.rep.name for a in db.query(Account).all()}
        assert owners["Old Route Bar"] == "Casey"
        assert owners["Unsure Bar"] == "Former rep (0004)"  # "Avery??" isn't guessed at
        # History keeps its real rep -- only ownership moves.
        assert {v.rep.name for v in db.query(Visit).all()} == {"Former rep (0004)"}
    finally:
        db.close()

    with open(import_env["tmp_path"] / "rep_assignment_review.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [(r["account_name"], r["sponsor_sheet_rep"]) for r in rows] == [("Unsure Bar", "Avery??")]


def test_accounts_of_a_rep_marked_as_left_move_on_the_next_import(import_env, monkeypatch):
    _write_mobisoft_csv(
        import_mobisoft.MOBISOFT_CSV,
        [{"CustName": "Moved Bar", "ActiveAgent": "0003", "DocDate": "01152026", "InvocieAmount": "50", "Incentive": ""}],
    )
    sheet = import_env["tmp_path"] / "sponsor.xlsx"
    _write_sponsor_sheet(sheet, [["Moved Bar", "", "C", "Avery", ""]])
    monkeypatch.setattr(import_mobisoft, "SPONSOR_ROUTE_SHEET", sheet)
    import_mobisoft.import_data()
    db = import_env["session_local"]()
    assert db.query(Account).one().rep.name == "Casey"
    db.query(Rep).filter_by(agent_code="0003").one().is_active = False
    db.commit()
    db.close()

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        assert db.query(Account).one().rep.name == "Avery"
        assert db.query(Visit).one().rep.name == "Casey"  # history keeps its real rep
    finally:
        db.close()


def test_pinata_address_is_tried_when_the_quickbooks_address_cannot_be_placed(import_env, monkeypatch):
    _write_mobisoft_csv(
        import_mobisoft.MOBISOFT_CSV,
        [
            {
                "CustName": "Publix #0057",
                "ActiveAgent": "0001",
                "DocDate": "01152026",
                "InvocieAmount": "100.00",
                "Incentive": "",
            }
        ],
    )
    pinata_query = "1920 SR 581, Wesley Chapel, FL 33544, USA"
    with open(import_mobisoft.PINATA_CSV, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([["LOCATION_NAME", "ADDRESS"], ["Publix #0057", pinata_query]])
    customer = import_mobisoft.QuickBooksCustomer(
        name="Publix #0057",
        street="2400 County Road 610",
        city="Wesley Chapel",
        state="FL",
        zip_code="33544",
        customer_type="Publix DSD",
    )
    _fake_quickbooks(monkeypatch, customer)
    # Both geocoders already know the QuickBooks spelling is a miss; the
    # Piñata spelling is a hit. Nothing reaches a real geocoder.
    qb_query = import_mobisoft.address_queries("2400 County Road 610", "Wesley Chapel", "FL", "33544")[0]
    with open(import_env["tmp_path"] / "geocode_cache.csv", "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(
            [
                ["query", "lat", "lon"],
                [qb_query, "", ""],
                ["census|" + qb_query, "", ""],
                [pinata_query, "28.19", "-82.35"],
            ]
        )

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        account = db.query(Account).one()
        assert (account.latitude, account.longitude) == (28.19, -82.35)
        assert account.street_address == "2400 County Road 610"  # QuickBooks address still shown
    finally:
        db.close()


def test_openstreetmap_road_or_town_results_are_not_used_as_pins(tmp_path):
    road = [{"lat": "27.83", "lon": "-82.76", "category": "highway", "type": "primary"}]
    census = [{"coordinates": {"x": -82.70, "y": 27.84}}]
    client, calls = _fake_geocoders(road, census)
    cache = import_mobisoft.GeocodeCache(tmp_path / "cache.csv")

    coords = cache.geocode("6100 Park Blvd N, Pinellas Park, FL 33781", client)

    assert coords == (27.84, -82.70)  # Census's house-level answer, not the road
    assert len(calls) == 2


def test_accounts_stacked_on_the_same_point_are_flagged():
    point = {"latitude": 27.8392956, "longitude": -82.7631141}
    accounts = [
        Account(name="Publix #0127", account_type=AccountType.GROCERY, city="X", rep_id=1, **point),
        Account(name="Publix #1388", account_type=AccountType.GROCERY, city="X", rep_id=1, **point),
        Account(name="Elsewhere", account_type=AccountType.BAR, city="X", rep_id=1, latitude=28.0, longitude=-82.0),
        Account(name="Unplaced", account_type=AccountType.BAR, city="X", rep_id=1),
    ]
    assert import_mobisoft.shared_map_points(accounts) == [["Publix #0127", "Publix #1388"]]


def test_business_query_drops_store_numbers_and_keeps_the_street():
    query = import_mobisoft.business_query("Publix #4420", "1200 Orange Blvd, Suite 2", "Zephyrhills", "FL", "33541")
    assert query == "Publix, 1200 Orange Blvd, Zephyrhills, FL 33541"


def test_business_name_drops_store_numbers_and_company_suffixes():
    assert import_mobisoft.business_name("Publix #4420") == "Publix"
    assert import_mobisoft.business_name("Sunset Brewing Co") == "Sunset Brewing"
    assert import_mobisoft.business_name("Bay Liquor Store LLC") == "Bay Liquor Store"


def test_business_search_result_must_be_tied_to_this_exact_store():
    pick = import_mobisoft.pick_business_result
    other_branch = {"lat": "1", "lon": "1", "category": "shop", "display_name": "Publix, 500, Main St, Dade City, 33525"}
    this_store = {"lat": "2", "lon": "2", "category": "shop", "display_name": "Publix, 12900, Clinton Ave, Dade City, 33525"}
    road = {"lat": "3", "lon": "3", "category": "highway", "display_name": "12900, US 301, Dade City, 33525"}

    # Same house number wins even when OpenStreetMap files it on a side street.
    assert pick([road, other_branch, this_store], "12900 US 301", "33525") is this_store
    # Several branches and no house-number match: don't guess.
    assert pick([other_branch, {**other_branch, "display_name": "Publix, 9, Elm St, 33525"}], "12900 US 301", "33525") is None
    # A single place in our ZIP is accepted; one elsewhere is not.
    assert pick([other_branch], "1 Nowhere Rd", "33525") is other_branch
    assert pick([other_branch], "1 Nowhere Rd", "34240") is None


@pytest.mark.parametrize("name", ["Anchors Tap'; DROP TABLE accounts; --", "Joe's Bar' OR '1'='1"])
def test_an_injection_string_in_a_customer_name_imports_as_that_name(import_env, name):
    # SQL injection through an export file: the name is stored as text.
    _write_mobisoft_csv(
        import_env["tmp_path"] / "mobisoft.csv",
        [{"CustName": name, "ActiveAgent": "0001", "DocDate": "01152026", "InvocieAmount": "100.00", "Incentive": ""}],
    )

    import_mobisoft.import_data()

    db = import_env["session_local"]()
    try:
        assert [a.name for a in db.query(Account)] == [name]
        assert db.query(Visit).count() == 1
    finally:
        db.close()
