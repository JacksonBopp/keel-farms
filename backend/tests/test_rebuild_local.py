from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import rebuild_local
from app.db.base import Base
from app.db.models import Account, AccountType, Rep, RepRole


def test_only_local_databases_count_as_local():
    assert rebuild_local.is_local_database(
        "postgresql+psycopg://localhost:5432/keelfarms"
    )
    assert rebuild_local.is_local_database("postgresql+psycopg://db:5432/keelfarms")
    assert rebuild_local.is_local_database("sqlite:///:memory:")
    assert not rebuild_local.is_local_database(
        "postgresql+psycopg://prod.example.com:5432/keelfarms"
    )


def test_refuses_a_remote_database(monkeypatch):
    monkeypatch.setattr(
        rebuild_local.settings, "database_url", "postgresql+psycopg://prod.example.com/db"
    )
    with pytest.raises(SystemExit, match="Refusing"):
        rebuild_local.rebuild(confirm=False)


def test_stops_before_wiping_when_raw_files_are_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(rebuild_local.settings, "database_url", "sqlite:///:memory:")
    monkeypatch.setattr(rebuild_local, "MOBISOFT_CSV", tmp_path / "missing.csv")
    dropped = []
    monkeypatch.setattr(rebuild_local.Base.metadata, "drop_all", lambda **_: dropped.append(True))

    with pytest.raises(SystemExit, match="nothing was changed"):
        rebuild_local.rebuild(confirm=False)
    assert not dropped


def test_overrides_survive_the_round_trip(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    monkeypatch.setattr(rebuild_local, "SessionLocal", session_factory)

    db = session_factory()
    rep = Rep(name="Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db.add_all(
        [
            Account(
                name="Kept",
                account_type=AccountType.BAR,
                city="Tampa",
                rep=rep,
                override_interval_days=21,
            ),
            Account(
                name="Gone", account_type=AccountType.BAR, city="Tampa", rep=rep, override_weekday=2
            ),
            Account(name="Pinned", account_type=AccountType.BAR, city="Tampa", rep=rep, override_grade="B"),
            Account(name="Plain", account_type=AccountType.BAR, city="Tampa", rep=rep),
        ]
    )
    db.commit()

    saved = rebuild_local.save_overrides()
    assert {s["name"]: (s["override_interval_days"], s["override_weekday"], s["override_grade"]) for s in saved} == {
        "Kept": (21, None, None),
        "Gone": (None, 2, None),
        "Pinned": (None, None, "B"),
    }

    # Simulate the rebuild: same accounts re-imported without overrides,
    # except one that no longer exists.
    db.query(Account).filter(Account.name == "Gone").delete()
    db.query(Account).update({Account.override_interval_days: None, Account.override_grade: None})
    db.commit()

    missing = rebuild_local.restore_overrides(saved)

    assert missing == ["Gone"]
    assert db.query(Account).filter_by(name="Kept").one().override_interval_days == 21
    assert db.query(Account).filter_by(name="Pinned").one().override_grade == "B"
    db.close()


def test_overrides_follow_the_mobisoft_code_not_the_name(monkeypatch):
    """Mobisoft renames accounts and chain stores share names, so a pin is
    put back on the account with the same customer code -- and an account
    without a code is matched by name only when the name is unique."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    monkeypatch.setattr(rebuild_local, "SessionLocal", session_factory)

    db = session_factory()
    rep = Rep(name="Rep", role=RepRole.ROUTE_PEDAL)
    db.add_all(
        [
            Account(name="Old Name", mobisoft_code="C100", account_type=AccountType.BAR, city="Tampa", rep=rep,
                    override_interval_days=14),
            Account(name="Publix", mobisoft_code="C200", account_type=AccountType.GROCERY, city="Tampa", rep=rep,
                    override_grade="A"),
            Account(name="Twin", account_type=AccountType.BAR, city="Tampa", rep=rep, override_weekday=3),
        ]
    )
    db.commit()
    saved = rebuild_local.save_overrides()

    # The rebuild: C100 was renamed in Mobisoft, a second "Publix" appeared
    # with another code, and a second "Twin" (no code) makes that name ambiguous.
    db.query(Account).delete()
    db.add_all(
        [
            Account(name="New Name", mobisoft_code="C100", account_type=AccountType.BAR, city="Tampa", rep=rep),
            Account(name="Publix", mobisoft_code="C300", account_type=AccountType.GROCERY, city="Lakeland", rep=rep),
            Account(name="Publix", mobisoft_code="C200", account_type=AccountType.GROCERY, city="Tampa", rep=rep),
            Account(name="Twin", account_type=AccountType.BAR, city="Tampa", rep=rep),
            Account(name="Twin", account_type=AccountType.BAR, city="Brandon", rep=rep),
        ]
    )
    db.commit()

    missing = rebuild_local.restore_overrides(saved)

    assert missing == ["Twin"]
    assert db.query(Account).filter_by(mobisoft_code="C100").one().override_interval_days == 14
    assert db.query(Account).filter_by(mobisoft_code="C200").one().override_grade == "A"
    assert db.query(Account).filter_by(mobisoft_code="C300").one().override_grade is None
    assert all(a.override_weekday is None for a in db.query(Account).filter_by(name="Twin"))
    db.close()


def test_reps_survive_the_round_trip(monkeypatch):
    """A manager's names, roles and "has left" -- and each rep's agent
    code -- live only in the database, so a rebuild must keep them."""
    session_factory = None

    def fresh_database():
        nonlocal session_factory
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        session_factory = sessionmaker(bind=engine)
        monkeypatch.setattr(rebuild_local, "SessionLocal", session_factory)

    fresh_database()
    db = session_factory()
    db.add_all(
        [
            Rep(
                name="Dana",
                role=RepRole.ROUTE_PEDAL,
                hire_date=date(2026, 5, 1),
                agent_code="0005",
            ),
            Rep(name="Agent 0007", role=None, needs_review=True, agent_code="0007"),
            Rep(name="Left", role=RepRole.SALES_UPSELL, is_active=False),
        ]
    )
    db.commit()
    db.close()

    saved = rebuild_local.save_reps()
    fresh_database()
    rebuild_local.restore_reps(saved)

    db = session_factory()
    reps = {r.name: r for r in db.query(Rep).all()}
    assert reps["Dana"].agent_code == "0005"
    assert (reps["Dana"].role, reps["Dana"].hire_date) == (RepRole.ROUTE_PEDAL, date(2026, 5, 1))
    assert (reps["Agent 0007"].role, reps["Agent 0007"].needs_review) == (None, True)
    assert reps["Left"].is_active is False
    db.close()
