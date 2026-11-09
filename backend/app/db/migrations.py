"""Schema migrations (Alembic, backend/alembic/).

A real-data install is created and kept current with `upgrade`, so a model
change becomes a migration that keeps the data instead of a rebuild that
loses it. The demo seed and rebuild_local still recreate every table from
the models, then `stamp` the result as current, so a later `upgrade` only
runs migrations written after it.

From backend/:  python -m app.db.migrations   (upgrade to the latest)
"""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import Connection

from app.db.base import engine

_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def _config(connection: Connection) -> Config:
    config = Config(str(_INI))
    config.attributes["connection"] = connection
    # Keep the caller's logging (and pytest's) as it is.
    config.attributes["configure_logger"] = False
    return config


def upgrade(connection: Connection, revision: str = "head") -> None:
    command.upgrade(_config(connection), revision)


def downgrade(connection: Connection, revision: str) -> None:
    command.downgrade(_config(connection), revision)


def stamp(connection: Connection, revision: str = "head") -> None:
    """Record that the tables already match `revision` (they were just
    created from the models), without running any migration."""
    command.stamp(_config(connection), revision)


if __name__ == "__main__":
    with engine.begin() as connection:
        upgrade(connection)
    print("Database is at the latest schema.")
