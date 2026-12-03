"""S-N3.3 Backup and Recovery: a backup restored into a clean database
gives back every row, and old backups are pruned (TC-N3.3.1)."""

import gzip
import json
import os
import time

import pytest
from sqlalchemy import create_engine

from app.db import backup, seed


def _sqlite(path):
    return create_engine(f"sqlite:///{path}", connect_args={"autocommit": False})


@pytest.fixture()
def demo(monkeypatch, tmp_path):
    """The synthetic demo database, as the source of a backup."""
    engine = _sqlite(tmp_path / "source.db")
    monkeypatch.setattr(seed, "engine", engine)
    seed.seed()
    monkeypatch.setattr(backup, "engine", engine)
    return engine


def test_a_backup_restores_every_row_into_a_clean_database(demo, monkeypatch, tmp_path):
    path = backup.backup(tmp_path / "backups")
    with demo.connect() as connection:
        before = backup.dump(connection)["tables"]

    clean = _sqlite(tmp_path / "restored.db")
    monkeypatch.setattr(backup, "engine", clean)
    started = time.perf_counter()
    counts = backup.restore(path)
    elapsed = time.perf_counter() - started

    with clean.connect() as connection:
        after = backup.dump(connection)["tables"]
    assert after == before  # every table, every row, every value
    assert counts["accounts"] == seed.TOTAL_ACCOUNTS and counts["visits"] > 1000
    assert elapsed < 4 * 60 * 60  # AC-N3.3.1; in practice a second or two


def test_an_empty_json_column_stays_sql_null_through_a_restore(demo, monkeypatch, tmp_path):
    # A dump reads SQL NULL and JSON null alike as None, so comparing dumps
    # can't see the difference; count the SQL NULLs directly.
    from sqlalchemy import JSON, func, select

    from app.db.base import Base

    def sql_nulls(engine):
        with engine.connect() as connection:
            return {
                f"{table.name}.{column.name}": connection.execute(
                    select(func.count()).select_from(table).where(column.is_(None))
                ).scalar()
                for table in Base.metadata.sorted_tables
                for column in table.columns
                if isinstance(column.type, JSON) and column.nullable
            }

    path = backup.backup(tmp_path / "backups")
    before = sql_nulls(demo)
    assert before["reps.standard_weekdays"] > 0 and before["accounts.blocked_weekdays"] > 0

    clean = _sqlite(tmp_path / "restored.db")
    monkeypatch.setattr(backup, "engine", clean)
    backup.restore(path)

    assert sql_nulls(clean) == before


def test_restoring_replaces_what_is_there(demo, tmp_path):
    path = backup.backup(tmp_path / "backups")
    seed.seed()  # the same database, reseeded after the backup
    counts = backup.restore(path)
    with demo.connect() as connection:
        assert len(backup.dump(connection)["tables"]["accounts"]) == counts["accounts"]


def test_only_the_newest_backups_are_kept(demo, tmp_path):
    folder = tmp_path / "backups"
    folder.mkdir()
    for day in range(1, 6):
        old = folder / f"keel-farms-202611{day:02d}-000000.json.gz"
        old.write_bytes(b"")
        os.utime(old, (0, 0))

    newest = backup.backup(folder, keep=3)

    kept = sorted(p.name for p in folder.iterdir())
    assert len(kept) == 3 and newest.name in kept
    assert "keel-farms-20261101-000000.json.gz" not in kept


def test_a_backup_from_another_schema_or_format_is_refused(demo, tmp_path):
    path = backup.backup(tmp_path / "backups")
    with gzip.open(path, "rt", encoding="utf-8") as f:
        data = json.load(f)

    with demo.begin() as connection, pytest.raises(ValueError, match="schema"):
        backup.load(connection, {**data, "revision": "9999"})

    wrong = tmp_path / "wrong.json.gz"
    with gzip.open(wrong, "wt", encoding="utf-8") as f:
        json.dump({**data, "format": 99}, f)
    with pytest.raises(ValueError, match="not a backup"):
        backup.restore(wrong)


def test_the_command_line_writes_and_restores(demo, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(backup, "BACKUP_DIR", tmp_path / "backups")
    backup.main([])
    (path,) = (tmp_path / "backups").iterdir()
    backup.main(["restore", str(path)])

    out = capsys.readouterr().out
    assert "Backed up to" in out and "Restored" in out


def test_failed_backup_does_not_publish_or_prune(demo, tmp_path, monkeypatch):
    folder = tmp_path / "backups"
    first = backup.backup(folder)
    with monkeypatch.context() as scoped:
        def fail_write(*_args, **_kwargs):
            raise OSError("disk write failed")

        scoped.setattr(backup.json, "dump", fail_write)
        with pytest.raises(OSError, match="disk write failed"):
            backup.backup(folder, keep=1)

    assert list(folder.iterdir()) == [first]


def test_a_partial_backup_is_named_apart_from_finished_ones(demo, tmp_path, monkeypatch):
    folder = tmp_path / "backups"
    seen = []
    real_dump = backup.json.dump

    def watch(data, f):
        seen.extend(p.name for p in folder.iterdir())
        real_dump(data, f)

    monkeypatch.setattr(backup.json, "dump", watch)
    backup.backup(folder)

    (partial,) = seen
    assert partial.startswith("keel-farms-") and partial.endswith(".partial")
    assert not list(folder.glob("*.partial"))


def test_a_partial_left_by_a_killed_backup_is_removed_and_never_kept(demo, tmp_path):
    """A backup killed mid-write (kill -9) cannot run its cleanup, so the
    next backup removes the partial file. Retention never counts one."""
    folder = tmp_path / "backups"
    folder.mkdir()
    leftover = folder / "keel-farms-k1ll3d.partial"
    leftover.write_bytes(b"")
    os.utime(leftover, (0, 0))
    # One a minute old may still be being written by another run: left alone.
    writing = folder / "keel-farms-wr1t1ng.partial"
    writing.write_bytes(b"")
    recent = time.time() - 60
    os.utime(writing, (recent, recent))

    newest = backup.backup(folder, keep=1)

    assert sorted(p.name for p in folder.iterdir()) == sorted([newest.name, writing.name])


def test_a_backup_started_during_another_does_not_break_it(demo, tmp_path, monkeypatch):
    """A manual backup during the scheduled one: the second run must not
    delete the first run's partial file, and both backups are published."""
    folder = tmp_path / "backups"
    real_dump = backup.json.dump
    second = []

    def overlap(data, f):
        monkeypatch.setattr(backup.json, "dump", real_dump)
        (partial,) = folder.glob("*.partial")
        earlier = time.time() - 60  # the first run began a minute ago
        os.utime(partial, (earlier, earlier))
        second.append(backup.backup(folder))
        real_dump(data, f)

    monkeypatch.setattr(backup.json, "dump", overlap)
    first = backup.backup(folder)

    assert sorted(folder.iterdir()) == sorted([first, *second])


def test_a_partial_that_cannot_be_deleted_does_not_stop_the_backup(demo, tmp_path, monkeypatch):
    """Windows refuses to delete a file another process (antivirus, the
    indexer) holds open. Tidying up must not cost the daily backup."""
    folder = tmp_path / "backups"
    folder.mkdir()
    locked = folder / "keel-farms-l0ck3d.partial"
    locked.write_bytes(b"")
    os.utime(locked, (0, 0))
    real_unlink = backup.Path.unlink

    def unlink(path, *args, **kwargs):
        if path == locked:
            raise PermissionError(13, "The process cannot access the file", str(path))
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(backup.Path, "unlink", unlink)
    newest = backup.backup(folder, keep=1)

    assert sorted(p.name for p in folder.iterdir()) == sorted([newest.name, locked.name])


def test_an_old_backup_another_run_already_pruned_does_not_fail_this_one(demo, tmp_path, monkeypatch):
    # Two overlapping runs can both pick the same oldest file to prune; the
    # second finds it gone. Its own backup is already published, so it must
    # not fail on that.
    folder = tmp_path / "backups"
    first = backup.backup(folder)
    gone = folder / "keel-farms-20200101-000000-000000.json.gz"  # listed, then deleted by the other run
    real_sorted = sorted
    monkeypatch.setattr(backup, "sorted", lambda paths: [gone, *real_sorted(paths)], raising=False)

    path = backup.backup(folder, keep=2)

    assert path.exists() and first.exists()
