"""The Mobisoft export reader, run against a synthetic fixture with one
example of every quirk found in the real export (see
tests/fixtures/README.md for what each line demonstrates). No database.
"""

import dataclasses
from datetime import date

import pytest

from app.db.mobisoft_reader import (
    ColumnMap,
    MobisoftFileError,
    parse_survey_date,
    read_survey_export,
)
from tests.mobisoft_fixture import FIXTURE, fixture_as_xlsx

HEADER = FIXTURE.read_text(encoding="utf-8").splitlines()[0]


def _read_fixture_csv():
    return read_survey_export(FIXTURE.name, FIXTURE.read_bytes())


def _csv(*lines: str) -> bytes:
    return "\n".join(lines).encode("utf-8")


def _comparable(rows):
    """Everything but the raw cell text, which differs by format by design."""
    return [dataclasses.replace(r, raw={}) for r in rows]


def test_reads_every_quirk_of_the_export():
    result = _read_fixture_csv()

    assert [r.row_number for r in result.rows] == [2, 3, 4, 5, 6, 8, 11, 14]
    assert result.repeated_header_rows == [7]
    assert [e.row_number for e in result.errors] == [9, 10, 12, 13]
    assert result.realigned_rows == [14]

    first = result.rows[0]
    assert first.cust_code == "101"  # "0101" -- leading zeros dropped, as Excel does
    assert first.agent_code == "0001"
    assert first.visit_date == date(2026, 3, 2)
    assert first.invoice_no == "9001" and first.invoice_amount == 150.0
    assert first.invoice_date == date(2026, 3, 2)


def test_same_invoice_on_two_surveys_is_two_rows_with_distinct_keys():
    rows = _read_fixture_csv().rows
    assert rows[0].row_key == "5001:9001"
    assert rows[1].row_key == "5002:9001"
    assert rows[1].incentives == ("New POD",)
    assert rows[1].sku_flavor == "Sweet Berry"


def test_one_survey_with_two_invoices_is_two_rows():
    tavern = [r for r in _read_fixture_csv().rows if r.survey_id == "5004"]
    assert [(r.row_key, r.invoice_amount) for r in tavern] == [("5004:9002", 80.0), ("5004:9003", 120.0)]
    assert tavern[0].incentives == ("New POD", "Fast Start Activation")
    assert tavern[0].demo_requested is True


def test_invoice_number_zero_is_a_visit_without_an_order():
    no_order = next(r for r in _read_fixture_csv().rows if r.survey_id == "5003")
    assert no_order.invoice_no is None
    assert no_order.invoice_amount == 0.0
    assert no_order.invoice_date is None
    assert no_order.row_key == "5003:0"
    assert no_order.incentives == ()  # Incentive "0" means none


def test_only_call_rows_are_calls():
    by_survey = {r.survey_id: r.contact_type for r in _read_fixture_csv().rows}
    assert by_survey["5005"] == "call"
    # Blank, "On Site", "None" and "0" in Type are all visits (AGENTS D8/D9).
    assert {by_survey[s] for s in ("5001", "5003", "5004", "5008")} == {"visit"}


def test_customer_name_split_at_its_comma_is_rejoined():
    """Mobisoft doesn't quote "Synthetic Spirits, Inc.", so every cell after
    the name lands one column to the right -- unrepaired, the invoice date
    would be read as the amount."""
    row = next(r for r in _read_fixture_csv().rows if r.survey_id == "5010")
    assert row.cust_name == "Synthetic Spirits, Inc."
    assert row.invoice_no == "9005"
    assert row.invoice_date == date(2026, 5, 5)
    assert row.invoice_amount == 75.0
    assert row.incentives == ()
    assert row.raw["Description"] == "Activity Log"


def test_a_suffix_that_is_not_after_the_name_is_left_alone():
    result = read_survey_export(
        "x.csv",
        _csv(HEADER, "0101,03022026,5001,0001,Shop,Activity Log,Inc.,No,,0,,0,,"),
    )
    assert result.realigned_rows == []
    assert result.rows[0].incentives == ("Inc.",)


def test_bad_rows_are_reported_not_imported():
    errors = {e.row_number: e.message for e in _read_fixture_csv().errors}
    assert "amount without an invoice" in errors[9]
    assert "not a date" in errors[10]
    assert "Duplicate of row 2" in errors[12]
    assert "has no InvocieAmount" in errors[13]


def test_xlsx_and_csv_give_the_same_rows():
    from_csv = _read_fixture_csv()
    from_xlsx = read_survey_export("export.xlsx", fixture_as_xlsx())

    assert _comparable(from_xlsx.rows) == _comparable(from_csv.rows)
    assert [e.row_number for e in from_xlsx.errors] == [e.row_number for e in from_csv.errors]
    assert from_xlsx.repeated_header_rows == from_csv.repeated_header_rows


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("09102026", date(2026, 9, 10)),
        ("9102026", date(2026, 9, 10)),  # Excel dropped the leading zero
        ("12312026", date(2026, 12, 31)),
        ("2026-09-10T00:00:00", date(2026, 9, 10)),  # a real Excel date cell
        ("13012026", None),  # month 13
        ("02302026", None),  # 30 February
        ("910202", None),  # too short
        ("", None),
    ],
)
def test_parse_survey_date(text, expected):
    assert parse_survey_date(text) == expected


def test_negative_amount_is_an_error():
    result = read_survey_export(
        "x.csv",
        _csv(HEADER, "0101,03022026,5001,0001,Shop,Activity Log,,No,,9001,03022026,-10.00,,"),
    )
    assert not result.rows
    assert "negative" in result.errors[0].message


def test_blank_lines_are_ignored():
    result = read_survey_export(
        "x.csv",
        _csv(HEADER, "", "0101,03022026,5001,0001,Shop,Activity Log,,No,,0,,0,,", ""),
    )
    assert len(result.rows) == 1 and not result.errors


def test_missing_required_column_rejects_the_file():
    header_without_amount = HEADER.replace(",InvocieAmount", "")
    with pytest.raises(MobisoftFileError, match="InvocieAmount"):
        read_survey_export("x.csv", _csv(header_without_amount))


def test_empty_file_is_rejected():
    with pytest.raises(MobisoftFileError, match="empty"):
        read_survey_export("x.csv", b"")


def test_unsupported_file_type_is_rejected():
    with pytest.raises(MobisoftFileError, match="Unsupported"):
        read_survey_export("export.xls", b"anything")


def test_unreadable_xlsx_is_rejected():
    with pytest.raises(MobisoftFileError, match="can't be opened"):
        read_survey_export("export.xlsx", b"not a workbook")


def test_a_renamed_column_is_a_config_change():
    """If Mobisoft fixes its 'InvocieAmount' typo, only the JSON changes."""
    default = ColumnMap.load()
    renamed = dataclasses.replace(default, columns={**default.columns, "invoice_amount": "InvoiceAmount"})
    content = _csv(
        HEADER.replace("InvocieAmount", "InvoiceAmount"),
        "0101,03022026,5001,0001,Shop,Activity Log,,No,,9001,03022026,42.50,,",
    )

    result = read_survey_export("x.csv", content, renamed)

    assert result.rows[0].invoice_amount == 42.5
    with pytest.raises(MobisoftFileError):
        read_survey_export("x.csv", content)  # the default mapping no longer fits


def test_column_map_loads_from_config():
    column_map = ColumnMap.load()
    assert column_map.columns["invoice_amount"] == "InvocieAmount"  # Mobisoft's own spelling
    assert "call" in column_map.call_types
