"""Grade history and the watch-before-dropping rule (AGENTS D24):
grading.py's rule, grade_history.py's records, and the APIs that show them.

Sessions don't autoflush, as app.db.base configures them.
"""

from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import import_mobisoft, rebuild_local
from app.db.base import Base
from app.db.models import (
    Account,
    AccountGradeHistory,
    AccountType,
    ImportBatch,
    Rep,
    RepRole,
    Visit,
)
from app.services.grade_history import import_grade_changes, record_grades, record_manager_grade
from app.services.grading import (
    DROPPED,
    FALLING_FAST,
    GRADED_IMPORT_SOURCE,
    WATCHING,
    GradeState,
    grade_account,
    grade_all_accounts,
    latest_grade_states,
)
from tests.test_imports_api import FIXTURE_BODY, env  # noqa: F401 -- env is a fixture

# Grading rules are tested on the exact date given (see conftest.grade_on_as_of).
pytestmark = pytest.mark.usefixtures("grade_on_as_of")

TODAY = date(2026, 9, 3)
MONTHS_IN_WINDOW = 150 / 30.44


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False)()
    yield session
    session.close()


def _account(db, monthly_sales, name="Store", last_visit_days_ago=10):
    """An established account selling `monthly_sales` a month over the
    150-day window, last visited `last_visit_days_ago` before TODAY."""
    rep = Rep(name=f"Rep for {name}", role=RepRole.ROUTE_PEDAL)
    account = Account(name=name, account_type=AccountType.LIQUOR_STORE, city="Plant City", rep=rep)
    db.add_all([rep, account])
    db.flush()
    # First visited over 150 days ago (established, SRS DS-2): full window.
    db.add(Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=151), sale_amount=0.0))
    db.add(Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=last_visit_days_ago),
                 sale_amount=round(monthly_sales * MONTHS_IN_WINDOW, 2)))
    db.commit()
    return account


def _set_monthly(account, monthly_sales):
    """Change what the account's sale visit sold."""
    sale = max(account.visits, key=lambda v: v.visit_date)
    sale.sale_amount = round(monthly_sales * MONTHS_IN_WINDOW, 2)


def _state(grade, flag=None, days_ago=0, from_latest_import=False):
    return GradeState(grade, flag, TODAY - timedelta(days=days_ago), from_latest_import)


def _batch(db):
    batch = ImportBatch(source=GRADED_IMPORT_SOURCE, filename="x.csv", file_sha256="0" * 64,
                        rows_in_file=0, rows_used=0, rows_left_out=0, visits_added=0)
    db.add(batch)
    db.flush()
    return batch


# --- the rule ---------------------------------------------------------------


def test_without_a_previous_grade_the_measured_grade_stands(db):
    account = _account(db, 380)

    assert grade_account(account, TODAY, None).grade == "B"


def test_a_better_grade_takes_effect_at_once(db):
    account = _account(db, 450)

    result = grade_account(account, TODAY, None, _state("B"))

    assert (result.grade, result.flag) == ("A", None)


@pytest.mark.parametrize("monthly", [399, 380, 360])  # 360 is exactly 10% under A's $400
def test_a_small_drop_keeps_the_grade_and_is_watched(db, monthly):
    account = _account(db, monthly)

    result = grade_account(account, TODAY, None, _state("A"))

    assert (result.grade, result.flag, result.interval_days) == ("A", WATCHING, 7)
    assert "under A's $400 cutoff" in result.reason
    # AC-6.1.3: the band of the grade it keeps, not only its floor.
    assert "A is $400+/month" in result.reason
    assert "drops to B if still under after the next visit, or on Oct 3" in result.reason


def test_more_than_the_margin_under_drops_at_once(db):
    account = _account(db, 350)  # 12.5% under A

    result = grade_account(account, TODAY, None, _state("A"))

    assert (result.grade, result.flag) == ("B", FALLING_FAST)
    assert result.reason.startswith("Down from A, 12% under its $400/month cutoff")


def test_a_fall_of_two_grades_is_falling_fast(db):
    account = _account(db, 100)

    result = grade_account(account, TODAY, None, _state("A"))

    assert (result.grade, result.flag) == ("C", FALLING_FAST)


def test_a_watched_account_still_under_after_its_next_visit_drops(db):
    # Watched since 20 days ago; visited 10 days ago, still under.
    account = _account(db, 380, last_visit_days_ago=10)

    result = grade_account(account, TODAY, None, _state("A", WATCHING, days_ago=20))

    assert (result.grade, result.flag) == ("B", DROPPED)
    assert "still under its cutoff after the next visit" in result.reason


def test_a_watched_account_with_no_visit_drops_after_30_days(db):
    # Its last visit was before the watch started.
    account = _account(db, 380, last_visit_days_ago=40)

    kept = grade_account(account, TODAY, None, _state("A", WATCHING, days_ago=29))
    dropped = grade_account(account, TODAY, None, _state("A", WATCHING, days_ago=30))

    assert (kept.grade, kept.flag) == ("A", WATCHING)
    assert (dropped.grade, dropped.flag) == ("B", DROPPED)
    assert "no visit in 30 days" in dropped.reason


def test_a_watched_account_back_over_its_cutoff_stops_being_watched(db):
    account = _account(db, 420)

    result = grade_account(account, TODAY, None, _state("A", WATCHING, days_ago=5))

    assert (result.grade, result.flag) == ("A", None)


def test_a_new_account_is_graded_on_its_sales_once_it_leaves_tbd(db):
    account = _account(db, 20)

    result = grade_account(account, TODAY, None, _state("TBD"))

    assert (result.grade, result.flag) == ("D", None)


def test_a_pinned_grade_ignores_the_previous_one(db):
    account = _account(db, 20)
    account.override_grade = "A"

    result = grade_account(account, TODAY, None, _state("B"))

    assert (result.grade, result.flag) == ("A", None)


def test_a_drop_stays_flagged_until_the_next_import(db):
    account = _account(db, 300)

    just_dropped = grade_account(account, TODAY, None, _state("B", FALLING_FAST, from_latest_import=True))
    later = grade_account(account, TODAY, None, _state("B", FALLING_FAST, from_latest_import=False))

    assert (just_dropped.grade, just_dropped.flag) == ("B", FALLING_FAST)
    assert (later.grade, later.flag) == ("B", None)


def test_the_flagged_import_source_is_the_mobisoft_import():
    assert GRADED_IMPORT_SOURCE == import_mobisoft.IMPORT_SOURCE


# --- recording --------------------------------------------------------------


def _history(db, account):
    return db.query(AccountGradeHistory).filter_by(account_id=account.id).order_by(AccountGradeHistory.id).all()


def test_first_grades_are_recorded_then_only_changes(db):
    steady = _account(db, 300, name="Steady")
    batch = _batch(db)

    first = record_grades(db, TODAY, batch)
    again = record_grades(db, TODAY + timedelta(days=1), batch)

    assert [(r.account_id, r.grade, r.cause, r.previous_grade) for r in first] == [(steady.id, "B", "first", None)]
    assert again == []


def test_a_watch_a_drop_and_a_recovery_are_each_recorded(db):
    account = _account(db, 450)
    record_grades(db, TODAY, None)  # A, its first grade
    db.commit()

    # Sales slip to just under A: watched, still A.
    _set_monthly(account, 380)
    batch = _batch(db)
    (watch,) = record_grades(db, TODAY + timedelta(days=1), batch)
    db.commit()
    # Then a visit with no order 5 days later, still under: dropped to B.
    db.add(Visit(account=account, rep=account.rep, visit_date=TODAY + timedelta(days=5), sale_amount=0.0))
    db.commit()
    (drop,) = record_grades(db, TODAY + timedelta(days=6), _batch(db))
    db.commit()

    assert (watch.grade, watch.previous_grade, watch.flag, watch.cause, watch.import_batch_id) == (
        "A", "A", WATCHING, "import", batch.id,
    )
    assert (drop.grade, drop.previous_grade, drop.flag) == ("B", "A", DROPPED)
    # Until the next import, the live grade still shows the drop.
    assert grade_all_accounts(db, TODAY + timedelta(days=6))[account.id].flag == DROPPED
    _batch(db)
    assert grade_all_accounts(db, TODAY + timedelta(days=6))[account.id].flag is None


def test_grading_a_past_day_ignores_grades_recorded_after_it(db):
    """A grade recorded later must not shape the grade of an earlier day:
    on TODAY this account has only its first grade, A, to compare with."""
    account = _account(db, 450)
    record_grades(db, TODAY, None)  # A
    db.commit()
    _set_monthly(account, 100)
    record_grades(db, TODAY + timedelta(days=10), _batch(db))  # falls to C
    db.commit()

    assert latest_grade_states(db, as_of=TODAY)[account.id].grade == "A"
    assert latest_grade_states(db)[account.id].grade == "C"
    assert latest_grade_states(db, as_of=TODAY - timedelta(days=1)) == {}


def test_an_import_lists_its_changes_drops_first(db):
    falling = _account(db, 450, name="Falling")
    watched = _account(db, 450, name="Watched")
    rising = _account(db, 300, name="Rising")
    record_grades(db, TODAY, None)
    _set_monthly(falling, 100)
    _set_monthly(watched, 390)
    _set_monthly(rising, 500)
    newcomer = Account(name="Newcomer", account_type=AccountType.BAR, city="Tampa", rep=rising.rep)
    db.add(newcomer)
    db.commit()
    batch = _batch(db)
    record_grades(db, TODAY + timedelta(days=1), batch)
    db.commit()

    changes = import_grade_changes(db, batch.id)

    assert [(c["account_name"], c["previous_grade"], c["grade"], c["flag"]) for c in changes["grade_changes"]] == [
        ("Falling", "A", "C", FALLING_FAST),
        ("Watched", "A", "A", WATCHING),
        ("Rising", "B", "A", None),
    ]
    assert changes["graded_first_time"] == 1  # the newcomer, TBD
    assert import_grade_changes(db, 999) is None


def test_a_manager_pin_and_unpin_are_recorded(db):
    account = _account(db, 300)
    record_grades(db, TODAY, None)

    account.override_grade = "A"
    pinned = record_manager_grade(db, account, TODAY)
    account.override_grade = None
    unpinned = record_manager_grade(db, account, TODAY)

    assert (pinned.grade, pinned.previous_grade, pinned.cause) == ("A", "B", "manager")
    assert (unpinned.grade, unpinned.previous_grade) == ("B", "A")
    assert unpinned.reason.startswith("Pin removed. Grade B")


# --- the APIs ---------------------------------------------------------------


def test_an_import_records_first_grades_and_a_preview_saves_none(env):  # noqa: F811
    client = env["client"]

    preview = client.post("/api/imports/mobisoft/preview", json=FIXTURE_BODY).json()
    db = env["db"]()
    assert db.query(AccountGradeHistory).count() == 0
    db.close()
    applied = client.post("/api/imports/mobisoft/apply", json=FIXTURE_BODY).json()

    for body in (preview, applied):
        assert (body["grade_changes"], body["graded_first_time"]) == ([], 5)
    assert client.get(f"/api/imports/{applied['batch_id']}/grade-changes").json() == {
        "grade_changes": [], "graded_first_time": 5,
    }
    assert client.get("/api/imports/999/grade-changes").status_code == 404


def test_pinning_a_grade_shows_in_the_account_history(env):  # noqa: F811
    client = env["client"]
    client.post("/api/imports/mobisoft/apply", json=FIXTURE_BODY)
    account_id = client.get("/api/accounts").json()[0]["id"]

    def pin(grade):
        body = {"override_interval_days": None, "override_weekday": None, "override_grade": grade}
        assert client.patch(f"/api/accounts/{account_id}/override", json=body).status_code == 200

    pin("A")
    pin("A")  # unchanged -- not recorded again
    pin(None)
    history = client.get(f"/api/accounts/{account_id}/grade-history").json()

    assert [h["cause"] for h in history] == ["manager", "manager", "first"]  # newest first
    assert history[1]["grade"] == "A"
    assert history[0]["reason"].startswith("Pin removed.")
    assert client.get("/api/accounts/999/grade-history").status_code == 404


def test_the_accounts_list_carries_the_grade_flag(env):  # noqa: F811
    client = env["client"]
    client.post("/api/imports/mobisoft/apply", json=FIXTURE_BODY)

    account = client.get("/api/accounts").json()[0]

    assert account["grade_flag"] is None
    assert account["grade_reason"]


# --- rebuild_local ------------------------------------------------------------


def test_grade_history_survives_a_rebuild(monkeypatch):
    session_factory = None

    def fresh_database():
        nonlocal session_factory
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        session_factory = sessionmaker(bind=engine, autoflush=False)
        monkeypatch.setattr(rebuild_local, "SessionLocal", session_factory)

    def add_accounts(names):
        db = session_factory()
        rep = Rep(name="Rep", role=RepRole.ROUTE_PEDAL)
        db.add_all(Account(name=n, account_type=AccountType.BAR, city="Tampa", rep=rep) for n in names)
        db.commit()
        return db

    fresh_database()
    db = add_accounts(["Kept", "Gone"])
    for account in db.query(Account).all():
        db.add(AccountGradeHistory(account=account, recorded_on=TODAY, grade="A", flag=WATCHING,
                                   monthly_sales=380.0, reason="watching", cause="import"))
    db.commit()
    db.close()

    saved = rebuild_local.save_grade_history()
    fresh_database()
    add_accounts(["Kept"]).close()
    missing = rebuild_local.restore_grade_history(saved)

    db = session_factory()
    (row,) = db.query(AccountGradeHistory).all()
    assert (row.account.name, row.grade, row.flag, row.recorded_on, row.import_batch_id) == (
        "Kept", "A", WATCHING, TODAY, None,
    )
    assert missing == ["Gone"]
    db.close()


def test_grade_history_follows_the_mobisoft_code_through_a_rename(monkeypatch):
    session_factory = None

    def fresh_database(accounts):
        nonlocal session_factory
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        session_factory = sessionmaker(bind=engine, autoflush=False)
        monkeypatch.setattr(rebuild_local, "SessionLocal", session_factory)
        db = session_factory()
        rep = Rep(name="Rep", role=RepRole.ROUTE_PEDAL)
        db.add_all(
            Account(name=name, mobisoft_code=code, account_type=AccountType.BAR, city="Tampa", rep=rep)
            for name, code in accounts
        )
        db.commit()
        return db

    db = fresh_database([("Bar & Grill", "C100")])
    db.add(AccountGradeHistory(account=db.query(Account).one(), recorded_on=TODAY, grade="B",
                               monthly_sales=250.0, reason="B", cause="first"))
    db.commit()
    db.close()

    saved = rebuild_local.save_grade_history()
    # Renamed in Mobisoft, and another account now has the old name.
    fresh_database([("Bar and Grill Tampa", "C100"), ("Bar & Grill", "C900")]).close()
    missing = rebuild_local.restore_grade_history(saved)

    db = session_factory()
    (row,) = db.query(AccountGradeHistory).all()
    assert (row.account.mobisoft_code, row.account.name, row.grade) == ("C100", "Bar and Grill Tampa", "B")
    assert missing == []
    db.close()
