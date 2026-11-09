"""The migrations build exactly the schema the models describe.

If a model changes without a migration, test_migrations_match_the_models
fails: run `python -m alembic revision --autogenerate -m "..."` from
backend/, check the generated file, and commit it with the model change.
"""

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from app.db import migrations
from app.db.base import Base


@pytest.fixture()
def engine(tmp_path):
    return create_engine(f"sqlite:///{tmp_path / 'migrated.db'}")


def test_migrations_match_the_models(engine):
    with engine.begin() as connection:
        migrations.upgrade(connection)
    with engine.connect() as connection:
        diff = compare_metadata(MigrationContext.configure(connection, opts={"compare_type": True}), Base.metadata)
    assert diff == [], f"The models changed without a migration: {diff}"


def test_downgrading_to_nothing_removes_every_table(engine):
    with engine.begin() as connection:
        migrations.upgrade(connection)
        migrations.downgrade(connection, "base")
    assert set(inspect(engine).get_table_names()) <= {"alembic_version"}


def test_a_database_built_from_the_models_can_be_stamped_then_upgraded(engine):
    """How seed.py and rebuild_local.py hand a database to the migrations."""
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        migrations.stamp(connection)
        migrations.upgrade(connection)  # nothing to run: already current
    with engine.connect() as connection:
        assert MigrationContext.configure(connection).get_current_revision() is not None
