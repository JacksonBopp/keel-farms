"""The synthetic Mobisoft export fixture, as .csv and as the .xlsx Excel
would make of it. Shared by the reader and importer tests."""

import csv
import io
import re
from pathlib import Path

import openpyxl

FIXTURE = Path(__file__).parent / "fixtures" / "mobisoft_surveys_synthetic.csv"


def _as_excel(value: str):
    """What Excel does to a CSV cell: numbers lose their leading zeros."""
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    if re.fullmatch(r"-?\d+\.\d+", value):
        return float(value)
    return value or None


def fixture_as_xlsx() -> bytes:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    with open(FIXTURE, newline="", encoding="utf-8") as f:
        for i, row in enumerate(csv.reader(f)):
            sheet.append(row if i == 0 else [_as_excel(v) for v in row])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
