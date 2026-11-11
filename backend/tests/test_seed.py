import pytest
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import migrations, seed
from app.db.models import Account, Prospect, Rep, Visit


def _transactional_sqlite(path):
    """SQLite that, like PostgreSQL, keeps CREATE and DROP TABLE inside the
    transaction (Python 3.12's autocommit=False), so these tests see what the
    hosted demo's database does."""
    return create_engine(f"sqlite:///{path}", connect_args={"autocommit": False})


def test_seed_builds_the_synthetic_demo_database(monkeypatch, tmp_path):
    # The hosted demo is rebuilt with this, so it must keep working as the
    # models change (it broke once when a new account type was added).
    engine = _transactional_sqlite(tmp_path / "demo.db")
    monkeypatch.setattr(seed, "engine", engine)

    seed.seed()

    db = sessionmaker(bind=engine)()
    try:
        assert db.query(Rep).count() == len(seed.REPS)
        assert db.query(Account).count() == seed.TOTAL_ACCOUNTS
        assert db.query(Visit).count() > 0
        assert db.query(Prospect).count() == seed.TOTAL_PROSPECTS
        # Synthetic only: nothing that looks like it came from a real import.
        assert db.query(Prospect).filter(Prospect.license_number.isnot(None)).count() == 0
        assert db.query(Account).filter(Account.quickbooks_name.isnot(None)).count() == 0
    finally:
        db.close()
    # Stamped at the latest migration, so a later upgrade has nothing to redo.
    with engine.connect() as connection:
        current = MigrationContext.configure(connection).get_current_revision()
    assert current == ScriptDirectory.from_config(migrations._config(None)).get_current_head()


def test_a_seed_that_fails_partway_leaves_the_old_data(monkeypatch, tmp_path):
    """The demo reseeds on every deploy while the old server is still up; a
    failure must not leave it serving empty tables."""
    engine = _transactional_sqlite(tmp_path / "demo.db")
    monkeypatch.setattr(seed, "engine", engine)
    seed.seed()

    def broken():
        raise RuntimeError("prospect generation failed")

    monkeypatch.setattr(seed, "make_prospects", broken)
    with pytest.raises(RuntimeError):
        seed.seed()

    db = sessionmaker(bind=engine)()
    try:
        assert db.query(Account).count() == seed.TOTAL_ACCOUNTS
        assert db.query(Prospect).count() == seed.TOTAL_PROSPECTS
    finally:
        db.close()


def test_seed_accounts_have_addresses_pins_in_their_town_and_a_few_to_place(monkeypatch, tmp_path):
    from app.services.distance import haversine_miles

    engine = _transactional_sqlite(tmp_path / "demo.db")
    monkeypatch.setattr(seed, "engine", engine)
    seed.seed()

    db = sessionmaker(bind=engine)()
    try:
        accounts = db.query(Account).all()
        assert all(a.street_address and a.zip_code == seed.CITY_CENTERS[a.city][2] for a in accounts)
        unplaced = [a for a in accounts if a.latitude is None]
        # Shown in the demo as "No location" (S-1.8), with an address to fix.
        assert len(unplaced) == len(seed.UNPLACED_ACCOUNTS)
        assert all(a.longitude is None and a.location_source is None for a in unplaced)
        for a in accounts:
            if a.latitude is None:
                continue
            town_lat, town_lon, _ = seed.CITY_CENTERS[a.city]
            assert haversine_miles(town_lat, town_lon, a.latitude, a.longitude) <= seed.TOWN_SPREAD_MILES + 0.1
    finally:
        db.close()
