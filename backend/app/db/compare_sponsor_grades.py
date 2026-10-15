"""Compare the app's A/B/C/D grades with the sponsor's own hand-made grades.

    python -m app.db.compare_sponsor_grades

Grades every account as of the last imported visit date, matches it to the
"ABCD" sheet of the sponsor's route workbook, and prints how often the two
agree. Every disagreement is written to grade_comparison.csv for review.
The sponsor's sheet is a snapshot from earlier in the season, so a perfect
match isn't expected -- this measures how close the app's judgment is to
theirs, and is the evidence behind the thresholds in grading.py.
"""

import csv
from collections import Counter

import openpyxl
from sqlalchemy import func, select

from app.db.base import SessionLocal
from app.db.import_mobisoft import DATA_DIR, SPONSOR_ROUTE_SHEET
from app.db.models import Account, Visit
from app.services.account_matching import NameIndex
from app.services.grading import GRADE_ORDER, grade_all_accounts

COMPARISON_CSV_OUT = DATA_DIR / "grade_comparison.csv"


def load_sponsor_grades(path) -> dict[str, tuple[str, str]]:
    """Account name -> (grade letter, sponsor's service frequency). C+/C/C-
    all count as C; rows without an A-D grade are skipped.
    """
    sheet = openpyxl.load_workbook(path, read_only=True, data_only=True)["ABCD"]
    rows = sheet.iter_rows(values_only=True)
    header = [str(h).strip() if h else "" for h in next(rows)]
    name_col, class_col = header.index("Account Name"), header.index("Class")
    freq_col = header.index("Suggested Service Frequency")
    grades = {}
    for row in rows:
        name, letter = row[name_col], str(row[class_col] or "").strip()[:1]
        if isinstance(name, str) and letter in GRADE_ORDER:
            grades[name.strip()] = (letter, str(row[freq_col] or "").strip())
    return grades


def main() -> None:
    sponsor = load_sponsor_grades(SPONSOR_ROUTE_SHEET)
    db = SessionLocal()
    try:
        as_of = db.execute(select(func.max(Visit.visit_date))).scalar_one()
        accounts = db.query(Account).all()
        ours = grade_all_accounts(db, as_of)
        index = NameIndex.from_names(sponsor)

        compared = []
        for account in accounts:
            match = index.match(account.name)
            grade = ours[account.id]
            if match.name and grade.grade in GRADE_ORDER:  # a new account (TBD) has no grade to compare
                theirs, their_freq = sponsor[match.name]
                compared.append((account.name, grade, theirs, their_freq))
    finally:
        db.close()

    def distance(a: str, b: str) -> int:
        return abs(GRADE_ORDER.index(a) - GRADE_ORDER.index(b))

    exact = sum(g.grade == theirs for _, g, theirs, _ in compared)
    within = sum(distance(g.grade, theirs) <= 1 for _, g, theirs, _ in compared)
    n = len(compared)
    print(f"Graded as of {as_of}. Accounts in both the app and the sponsor's sheet: {n}")
    print(f"Same grade: {exact} ({exact / n:.0%})   Within one grade: {within} ({within / n:.0%})")
    print("\nRows = sponsor's grade, columns = app's grade")
    pairs = Counter((theirs, g.grade) for _, g, theirs, _ in compared)
    print("      " + "".join(f"{g:>6}" for g in GRADE_ORDER))
    for theirs in GRADE_ORDER:
        print(f"{theirs:>6}" + "".join(f"{pairs[(theirs, g)]:>6}" for g in GRADE_ORDER))

    with open(COMPARISON_CSV_OUT, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["account_name", "sponsor_grade", "sponsor_frequency", "app_grade", "app_action", "app_reason"])
        for name, grade, theirs, their_freq in sorted(compared, key=lambda c: -distance(c[1].grade, c[2])):
            if grade.grade != theirs:
                writer.writerow([name, theirs, their_freq, grade.grade, grade.action, grade.reason])
    print(f"\nDisagreements written to {COMPARISON_CSV_OUT}")


if __name__ == "__main__":
    main()
