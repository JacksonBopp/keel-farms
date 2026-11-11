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


# Invented rep names for agent codes 0001-0004 (S-N1.1): the real ones live
# only in the local data/raw/sponsor/known_reps.json, which tests never read.
TEST_KNOWN_REPS = {
    "0001": {"name": "Avery", "role": "sales_upsell"},
    "0002": {"name": "Blake", "role": "route_pedal"},
    "0003": {"name": "Casey", "role": "sales_upsell"},
    "0004": {"name": "Former rep (0004)", "role": "route_pedal", "is_active": False},
}


@pytest.fixture(autouse=True)
def _invented_known_reps(tmp_path_factory, monkeypatch):
    import json

    from app.db import import_mobisoft

    path = tmp_path_factory.mktemp("sponsor") / "known_reps.json"
    path.write_text(json.dumps(TEST_KNOWN_REPS), encoding="utf-8")
    monkeypatch.setattr(import_mobisoft, "KNOWN_REPS_JSON", path)
