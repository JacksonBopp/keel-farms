import pytest


@pytest.fixture()
def grade_on_as_of(monkeypatch):
    """Grade on exactly the date a test asks for.

    In the app, grades are measured on grading_date(): never past the
    latest visit in the data, so a stale export doesn't demote accounts
    (tested in test_grading_date.py). Tests of the grading rules
    themselves build a few sparse visits and move `as_of` forward to mean
    "time passed"; this keeps that meaning for them.
    """
    from app.services import grade_history, grading, recommendation

    def same_date(db, as_of):
        return as_of

    for module in (grading, grade_history, recommendation):
        monkeypatch.setattr(module, "grading_date", same_date)
