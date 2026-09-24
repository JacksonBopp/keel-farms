"""Alembic environment.

The database URL is read from the application's own settings
(`app.core.config`), not from `sqlalchemy.url` in alembic.ini, so there is
exactly one place a connection string is configured. That also means
migrations honour `DATABASE_URL` from `.env` without anyone having to
remember to keep two files in sync.

`target_metadata` is the application's `Base.metadata`, which is what makes
`alembic revision --autogenerate` work. Importing `app.db.models` for its
side effect is required: without it the metadata object is empty and
autogenerate would cheerfully generate a migration dropping every table.
"""

from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context
from app.core.config import settings
from app.db import models  # noqa: F401  -- registers the models on Base.metadata
from app.db.base import Base

config = context.config

# Only fall back to the application settings when a URL has not already been
# supplied by the caller.
#
# This guard is load-bearing. Setting it unconditionally means a caller that
# passes its own URL -- notably the migration tests, which point at a throwaway
# SQLite file -- has that URL silently replaced by DATABASE_URL, and the
# migration runs against the developer's real database instead. `alembic
# downgrade base` in a test then drops every table in the development database.
# That is not hypothetical; it happened, and the tests still passed, because
# they were consistently looking at the wrong database.
if not config.get_main_option("sqlalchemy.url", None):
    config.set_main_option("sqlalchemy.url", settings.database_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Emit SQL to stdout without a live database ('alembic upgrade --sql')."""
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        # SQLite cannot ALTER most things in place; batch mode rewrites the
        # table instead. Harmless on PostgreSQL, and it keeps the SQLite-backed
        # migration tests able to exercise the same migration scripts.
        render_as_batch=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations against a live connection."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
