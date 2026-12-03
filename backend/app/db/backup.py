"""Back up the database to one file, and restore it (Specification S-N3.3).

    python -m app.db.backup                    # write a backup, keep the newest KEEP
    python -m app.db.backup restore FILE       # load FILE into an empty database

A backup is every table's rows plus the schema revision they belong to, as
gzipped JSON. It needs nothing but the app itself -- no pg_dump -- so it
runs the same on the sponsor's machine and on a laptop, against PostgreSQL
or SQLite. Run it daily (Windows Task Scheduler or cron; see docs/operations.md):
a daily backup bounds what a failure can lose to one day, and anything newer
can be re-imported from the source exports.

Backups hold real customer data: BACKUP_DIR must stay on a machine the team
or the sponsor controls (S-N1.1), and backend/backups/ is git-ignored.
"""

import argparse
import base64
import gzip
import json
import os
import sys
import time as clock
from datetime import date, datetime, time, timezone
from enum import Enum
from pathlib import Path
from tempfile import NamedTemporaryFile

from alembic.migration import MigrationContext
from sqlalchemy import Date, DateTime, Time, delete, func, select, text
from sqlalchemy.engine import Connection

import app.db.models  # noqa: F401 -- registers every table on Base.metadata
from app.db import migrations
from app.db.base import Base, engine

BACKUP_DIR = Path(os.environ.get("BACKUP_DIR", Path(__file__).resolve().parents[2] / "backups"))
KEEP = 14
FORMAT = 1
PARTIAL = ".partial"  # a backup still being written; never matches keel-farms-*.json.gz
STALE = 60 * 60  # seconds; an older partial is a dead run's, not one still writing


def _encode(value):
    if isinstance(value, Enum):
        return value.name
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, bytes):
        return base64.b64encode(value).decode()
    return value


def _decode(column, value):
    if value is None:
        return None
    if isinstance(column.type, DateTime):
        return datetime.fromisoformat(value)
    if isinstance(column.type, Date):
        return date.fromisoformat(value)
    if isinstance(column.type, Time):
        return time.fromisoformat(value)
    return value


def dump(connection: Connection) -> dict:
    """Every table's rows, in an order that restores without breaking a
    foreign key (Base.metadata.sorted_tables: parents first)."""
    return {
        "format": FORMAT,
        "created_at": datetime.now(tz=timezone.utc).isoformat(),
        "revision": MigrationContext.configure(connection).get_current_revision(),
        "tables": {
            table.name: [
                {key: _encode(value) for key, value in row._mapping.items()}
                for row in connection.execute(select(table).order_by(*table.primary_key.columns))
            ]
            for table in Base.metadata.sorted_tables
        },
    }


def load(connection: Connection, backup: dict) -> dict[str, int]:
    """Replace every table's rows with the backup's. The schema must be at
    the backup's revision (restore() upgrades an empty database to it)."""
    current = MigrationContext.configure(connection).get_current_revision()
    if current != backup["revision"]:
        raise ValueError(f"Database is at schema {current}, the backup at {backup['revision']}")
    for table in reversed(Base.metadata.sorted_tables):
        connection.execute(delete(table))
    counts = {}
    for table in Base.metadata.sorted_tables:
        rows = [
            {key: _decode(table.columns[key], value) for key, value in row.items()}
            for row in backup["tables"].get(table.name, [])
        ]
        if rows:
            connection.execute(table.insert(), rows)
        counts[table.name] = len(rows)
    if connection.dialect.name == "postgresql":
        # Rows came in with their ids; move each id sequence past them.
        for table in Base.metadata.sorted_tables:
            if "id" in table.columns and counts[table.name]:
                top = connection.execute(select(func.max(table.c.id))).scalar()
                connection.execute(text(f"SELECT setval(pg_get_serial_sequence('{table.name}', 'id'), {top})"))
    return counts


def backup(directory: Path | None = None, keep: int = KEEP) -> Path:
    """Write a backup file (to BACKUP_DIR by default) and delete all but
    the newest `keep`."""
    started = clock.time()
    directory = directory or BACKUP_DIR
    if keep < 1:
        raise ValueError("Keep at least one backup")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    # A run killed mid-write (kill -9, power loss) never reaches its cleanup
    # below; remove what such runs left, but not a file a run that is still
    # going (a manual backup during the scheduled one) is writing. A file
    # that cannot be deleted now (locked on Windows) waits for the next run.
    for stale in directory.glob(f"keel-farms-*{PARTIAL}"):
        try:
            if stale.stat().st_mtime < started - STALE:
                stale.unlink()
        except OSError:
            pass
    with engine.connect() as connection:
        if connection.dialect.name == "postgresql":
            connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        data = dump(connection)
    path = directory / f"keel-farms-{datetime.now(tz=timezone.utc):%Y%m%d-%H%M%S-%f}.json.gz"
    # Keep incomplete writes out of retention and publish in the same directory.
    with NamedTemporaryFile(
        dir=directory, prefix="keel-farms-", suffix=PARTIAL, delete=False
    ) as temporary:
        pending = Path(temporary.name)
    try:
        with gzip.open(pending, "wt", encoding="utf-8") as f:
            json.dump(data, f)
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
    for old in sorted(directory.glob("keel-farms-*.json.gz"))[:-keep]:
        # Another run may have pruned the same file a moment ago.
        old.unlink(missing_ok=True)
    return path


def restore(path: Path) -> dict[str, int]:
    """Bring the database to the backup's schema revision, then load it."""
    with gzip.open(path, "rt", encoding="utf-8") as f:
        data = json.load(f)
    if data.get("format") != FORMAT:
        raise ValueError(f"{path} is not a backup this version can read")
    with engine.begin() as connection:
        migrations.upgrade(connection, data["revision"] or "head")
        return load(connection, data)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("backup", help="write a backup (the default)")
    restore_parser = sub.add_parser("restore", help="load a backup into the database")
    restore_parser.add_argument("file", type=Path)
    args = parser.parse_args(argv)

    started = clock.perf_counter()
    if args.command == "restore":
        counts = restore(args.file)
        print(f"Restored {sum(counts.values())} rows from {args.file} in {clock.perf_counter() - started:.1f} s.")
    else:
        path = backup()
        print(f"Backed up to {path} in {clock.perf_counter() - started:.1f} s.")


if __name__ == "__main__":
    main(sys.argv[1:])
