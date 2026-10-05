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
            Account(name="Plain", account_type=AccountType.BAR, city="Tampa", rep=rep),
        ]
    )
    db.commit()

    saved = rebuild_local.save_overrides()
    assert saved == {"Kept": (21, None), "Gone": (None, 2)}

    # Simulate the rebuild: same accounts re-imported without overrides,
    # except one that no longer exists.
    db.query(Account).filter(Account.name == "Gone").delete()
    db.query(Account).update({Account.override_interval_days: None})
    db.commit()

    missing = rebuild_local.restore_overrides(saved)

    assert missing == ["Gone"]
    assert db.query(Account).filter_by(name="Kept").one().override_interval_days == 21
    db.close()
