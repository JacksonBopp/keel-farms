"""Migrations must stay in step with the models.

The application builds its schema from Alembic migrations; the rest of this
suite builds it from `Base.metadata.create_all`. Those are two descriptions of
the same schema, and nothing stops them drifting apart -- someone adds a column
to `models.py`, the tests pass because `create_all` reflects the model, and the
failure only shows up when a real database is migrated.

`test_migrations_match_models` closes that gap: it migrates a real (throwaway)
database and asks Alembic to diff the result against the models. A missing
migration becomes a red test here, not a production surprise.

These run against SQLite for speed and so CI needs no database service. That
covers table and column drift, which is the realistic failure. It does NOT
cover PostgreSQL-specific behaviour -- notably that `drop_table` leaves enum
types behind, which is why `0001` drops them explicitly. Verify dialect-specific
migration behaviour against the real database before merging (see README).
"""

from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.command import downgrade, upgrade
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from app.db.base import Base

BACKEND_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def db_url(tmp_path: Path) -> str:
    """Throwaway SQLite file for one test.

    A file, not `:memory:` -- Alembic opens its own connections, and each new
    connection to an in-memory SQLite database gets a *different* empty
    database, so the migration would appear to do nothing.
    """
    return f"sqlite:///{tmp_path / 'test.db'}"


@pytest.fixture()
def alembic_config(db_url: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", db_url)
    return config


def _tables_at(url: str) -> set[str]:
    """Table names at `url`, refusing to touch anything but throwaway SQLite.

    These tests run `downgrade base`, which drops every table. Asserting the
    dialect here means a misconfiguration can only ever fail a test, never
    destroy a real database. Read `alembic/env.py` before weakening this.
    """
    assert url.startswith("sqlite:///"), f"migration tests must target SQLite, got {url!r}"

    engine = create_engine(url)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_env_does_not_override_an_explicit_url(alembic_config: Config, db_url: str) -> None:
    """Running a migration must not repoint the caller's configured URL.

    `alembic/env.py` falls back to DATABASE_URL, which is correct on the command
    line and catastrophic in a test if it *overrides* rather than falls back --
    every migration test would silently operate on the developer's real
    database. This asserts the fallback stays a fallback.
    """
    upgrade(alembic_config, "head")

    assert alembic_config.get_main_option("sqlalchemy.url") == db_url


def test_migrations_match_models(alembic_config: Config, db_url: str) -> None:
    """A migrated database and the models must describe the same schema."""
    upgrade(alembic_config, "head")

    assert db_url.startswith("sqlite:///")
    engine = create_engine(db_url)
    try:
        with engine.connect() as connection:
            context = MigrationContext.configure(connection)
            diff = compare_metadata(context, Base.metadata)
    finally:
        engine.dispose()

    assert diff == [], (
        "Models and migrations have drifted apart. Alembic reports:\n"
        f"{diff}\n\n"
        "Generate the missing migration with:\n"
        "  alembic revision --autogenerate -m '<what changed>'"
    )


def test_migrations_create_every_expected_table(alembic_config: Config, db_url: str) -> None:
    """Guards against a migration that runs but silently creates nothing."""
    upgrade(alembic_config, "head")

    assert set(Base.metadata.tables) <= _tables_at(db_url)


def test_downgrade_removes_every_table(alembic_config: Config, db_url: str) -> None:
    """Downgrade must be a real inverse, not a partial one.

    An incomplete downgrade is how a "clean" database ends up with leftovers
    that make the next upgrade behave differently than it does on a fresh one.
    """
    upgrade(alembic_config, "head")
    downgrade(alembic_config, "base")

    # alembic_version is Alembic's own bookkeeping and is expected to survive.
    assert _tables_at(db_url) - {"alembic_version"} == set()


def test_upgrade_is_repeatable_after_downgrade(alembic_config: Config, db_url: str) -> None:
    """upgrade -> downgrade -> upgrade must leave a complete schema."""
    upgrade(alembic_config, "head")
    downgrade(alembic_config, "base")
    upgrade(alembic_config, "head")

    assert set(Base.metadata.tables) <= _tables_at(db_url)
