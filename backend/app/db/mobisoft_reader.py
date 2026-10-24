"""Read a Mobisoft "Sales Surveys" export (.xlsx or .csv) into validated rows.

The first step of the upload pipeline. It only parses and checks the file --
nothing here touches the database -- so the same rows can feed both an
upload preview and the import itself.

Each quirk handled below was found in the real export (the synthetic
fixture in tests/fixtures/ has an example of every one):

- Dates are MMDDYYYY numbers. Excel drops the leading zero, so 10 Sep 2026
  arrives as 9102026 from an .xlsx and as "09102026" from a .csv.
- CustCode, DocNum and ActiveAgent arrive as floats from an .xlsx (101.0),
  so codes are compared without leading zeros.
- The header row repeats once mid-file, and rows are ragged (trailing
  empty cells are dropped).
- A comma in a customer name isn't escaped: "Acme, Inc." arrives as two
  cells ("Acme" and "Inc."), pushing every later cell one column right. The
  name is rejoined and the row realigned (and reported, never silently).
- InvoiceDocNum 0 means the visit produced no order (amount 0) -- a real
  zero, not missing data. An amount on such a row is reported as an error,
  never imported as a sale.
- One survey (DocNum) can carry two invoices, so a row is identified by
  (DocNum, InvoiceDocNum), not DocNum alone.

Column names live in sources/mobisoft_surveys.json, so a renamed export
column is a config change, not a code change.
"""

import csv
import io
import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import openpyxl

COLUMN_MAP_PATH = Path(__file__).with_name("sources") / "mobisoft_surveys.json"
# Mobisoft agent codes are four digits ("0001"); the existing reps table
# stores them that way, so they're padded back after Excel strips them.
AGENT_CODE_WIDTH = 4
# A blank cell in an .xlsx exported from Mobisoft often holds 0 instead.
_BLANK = {"", "0"}
_DIGITS_RE = re.compile(r"\d+")
_MMDDYYYY_RE = re.compile(r"\d{7,8}")
# The second half of a customer name split at its comma ("Acme, Inc.").
_SPLIT_NAME_SUFFIX_RE = re.compile(r"(inc|llc|co|corp|ltd)\.?", re.IGNORECASE)


class MobisoftFileError(ValueError):
    """The file as a whole can't be read: wrong type, empty, or missing columns."""


class _RowProblem(ValueError):
    """One row can't be read; it is reported, and the rest of the file continues."""


@dataclass(frozen=True)
class ColumnMap:
    """Which export column holds each field, and which fields are required."""

    columns: dict[str, str]
    required: tuple[str, ...]
    call_types: frozenset[str]

    @classmethod
    def load(cls, path: Path = COLUMN_MAP_PATH) -> "ColumnMap":
        config = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            columns=dict(config["columns"]),
            required=tuple(config["required"]),
            call_types=frozenset(t.strip().lower() for t in config["call_types"]),
        )


@dataclass(frozen=True)
class SurveyRow:
    row_number: int  # line in the file, counting the header as 1
    cust_code: str
    cust_name: str
    agent_code: str
    survey_id: str
    visit_date: date
    contact_type: str  # "visit" or "call" -- calls are kept apart (AGENTS D9)
    invoice_no: str | None  # None: the visit produced no order
    invoice_date: date | None
    invoice_amount: float  # 0.0 when there is no order
    incentives: tuple[str, ...]
    sku_flavor: str | None
    demo_requested: bool | None
    raw: dict[str, str]  # the row's cells as text, keyed by export column name

    @property
    def row_key(self) -> str:
        """Stable identity of this row across uploads of the full history."""
        return f"{self.survey_id}:{self.invoice_no or 0}"


@dataclass(frozen=True)
class RowError:
    row_number: int
    message: str
    raw: dict[str, str]


@dataclass
class ReadResult:
    rows: list[SurveyRow] = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)
    repeated_header_rows: list[int] = field(default_factory=list)
    # Rows whose customer name had been split at a comma and were realigned.
    realigned_rows: list[int] = field(default_factory=list)


def read_survey_export(filename: str, content: bytes, column_map: ColumnMap | None = None) -> ReadResult:
    """Parse an uploaded export. Raises MobisoftFileError if the file can't
    be used at all; problems with individual rows are returned in .errors.
    """
    column_map = column_map or ColumnMap.load()
    suffix = Path(filename).suffix.lower()
    if suffix == ".xlsx":
        lines = _xlsx_lines(content)
    elif suffix == ".csv":
        lines = _csv_lines(content)
    else:
        raise MobisoftFileError(f"Unsupported file type '{suffix or filename}' -- upload the .xlsx or .csv export")
    return _parse_lines(lines, column_map)


def parse_survey_date(text: str) -> date | None:
    """MMDDYYYY with or without its leading zero ("9102026" or "09102026"),
    or an ISO date from a real Excel date cell. None if it isn't a date."""
    text = text.strip()
    if _MMDDYYYY_RE.fullmatch(text):
        padded = text.zfill(8)
        try:
            return date(int(padded[4:]), int(padded[:2]), int(padded[2:4]))
        except ValueError:
            return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value).strip()


def _xlsx_lines(content: bytes) -> Iterator[list[str]]:
    try:
        workbook = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # openpyxl raises several unrelated types for a bad file
        raise MobisoftFileError("This .xlsx file can't be opened -- is it the Mobisoft export?") from exc
    try:
        for row in workbook.worksheets[0].iter_rows(values_only=True):
            yield [_cell_text(v) for v in row]
    finally:
        workbook.close()


def _csv_lines(content: bytes) -> Iterator[list[str]]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise MobisoftFileError("This .csv file isn't UTF-8 text -- is it the Mobisoft export?") from exc
    for row in csv.reader(io.StringIO(text)):
        yield [cell.strip() for cell in row]


def _parse_lines(lines: Iterable[list[str]], column_map: ColumnMap) -> ReadResult:
    lines = iter(lines)
    header = next(lines, None)
    if not header or not any(header):
        raise MobisoftFileError("The file is empty")
    index = {name.strip(): i for i, name in enumerate(header) if name.strip()}
    missing = [column_map.columns[f] for f in column_map.required if column_map.columns[f] not in index]
    if missing:
        raise MobisoftFileError(f"Missing required column(s): {', '.join(missing)}")

    cust_code_column = column_map.columns["cust_code"]
    name_at = index[column_map.columns["cust_name"]]
    result = ReadResult()
    first_seen: dict[str, int] = {}
    for row_number, cells in enumerate(lines, start=2):
        if len(cells) > name_at + 1 and _SPLIT_NAME_SUFFIX_RE.fullmatch(cells[name_at + 1]):
            cells = [*cells[:name_at], f"{cells[name_at]}, {cells[name_at + 1]}", *cells[name_at + 2 :]]
            result.realigned_rows.append(row_number)
        raw = {name: (cells[i] if i < len(cells) else "") for name, i in index.items()}
        if not any(raw.values()):
            continue
        if raw[cust_code_column] == cust_code_column:
            result.repeated_header_rows.append(row_number)
            continue
        try:
            row = _parse_row(row_number, raw, column_map)
        except _RowProblem as problem:
            result.errors.append(RowError(row_number, str(problem), raw))
            continue
        if row.row_key in first_seen:
            message = f"Duplicate of row {first_seen[row.row_key]} (same survey and invoice number)"
            result.errors.append(RowError(row_number, message, raw))
            continue
        first_seen[row.row_key] = row_number
        result.rows.append(row)
    return result


def _parse_row(row_number: int, raw: dict[str, str], column_map: ColumnMap) -> SurveyRow:
    names = column_map.columns

    def text(field_name: str) -> str:
        return raw.get(names.get(field_name, ""), "").strip()

    invoice_no = _invoice_number(text("invoice_no"), names["invoice_no"])
    return SurveyRow(
        row_number=row_number,
        cust_code=_code(text("cust_code"), names["cust_code"]),
        cust_name=_required(text("cust_name"), names["cust_name"]),
        agent_code=_code(text("agent_code"), names["agent_code"]).zfill(AGENT_CODE_WIDTH),
        survey_id=_code(text("survey_id"), names["survey_id"]),
        visit_date=_date(text("visit_date"), names["visit_date"]),
        contact_type="call" if text("contact_type").lower() in column_map.call_types else "visit",
        invoice_no=invoice_no,
        invoice_date=_optional_date(text("invoice_date"), names.get("invoice_date", "")) if invoice_no else None,
        invoice_amount=_amount(text("invoice_amount"), names["invoice_amount"], invoice_no, names["invoice_no"]),
        incentives=tuple(t.strip() for t in text("incentives").split(",") if t.strip() not in _BLANK),
        sku_flavor=None if text("sku_flavor") in _BLANK else text("sku_flavor"),
        demo_requested={"yes": True, "no": False}.get(text("demo_requested").lower()),
        raw=raw,
    )


def _required(value: str, column: str) -> str:
    if not value:
        raise _RowProblem(f"{column} is blank")
    return value


def _code(value: str, column: str) -> str:
    """Numeric codes without leading zeros, so "0101", "101" and 101.0 match."""
    if not _DIGITS_RE.fullmatch(_required(value, column)):
        raise _RowProblem(f"{column} '{value}' is not a number")
    return str(int(value))


def _invoice_number(value: str, column: str) -> str | None:
    if value in _BLANK:
        return None
    if not _DIGITS_RE.fullmatch(value):
        raise _RowProblem(f"{column} '{value}' is not a number")
    return str(int(value)) if int(value) else None


def _date(value: str, column: str) -> date:
    parsed = parse_survey_date(_required(value, column))
    if parsed is None:
        raise _RowProblem(f"{column} '{value}' is not a date (expected MMDDYYYY)")
    return parsed


def _optional_date(value: str, column: str) -> date | None:
    return None if value in _BLANK else _date(value, column)


def _amount(value: str, column: str, invoice_no: str | None, invoice_column: str) -> float:
    if not value:
        if invoice_no:
            raise _RowProblem(f"{invoice_column} {invoice_no} has no {column}")
        return 0.0
    try:
        amount = float(value.replace(",", "").replace("$", ""))
    except ValueError as exc:
        raise _RowProblem(f"{column} '{value}' is not a number") from exc
    if invoice_no is None and amount != 0:
        raise _RowProblem(
            f"{column} is {value} but {invoice_column} is 0 -- an amount without an invoice"
            " (possibly a date typed into the wrong column)"
        )
    if amount < 0:
        raise _RowProblem(f"{column} {value} is negative -- the business has no credits or returns")
    return amount
