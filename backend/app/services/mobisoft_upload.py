"""Uploading a Mobisoft export from the app: preview it, then apply it.

Every export is the full history (AGENTS D13), so the manager first sees
what the file would change -- new / unchanged / changed / missing surveys,
rows left out, new accounts and new agent codes -- and only then applies
it. Both run the same import (import_mobisoft.run_import); a preview rolls
its transaction back and skips the map-pin lookups, and an apply commits
everything in one transaction, so a failed apply changes nothing.

Uploads write to whatever database DATABASE_URL points at; there is no
login (AGENTS D12). One import runs at a time.
"""

import hashlib
import threading
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.import_mobisoft import IMPORT_SOURCE, ImportOutcome, run_import
from app.db.models import ImportBatch

MAX_UPLOAD_BYTES = 10_000_000

# One import at a time in this server process. Two at once would compare
# the same file against the same stored surveys and both add its new ones.
_import_lock = threading.Lock()


class ImportBusyError(Exception):
    pass


class AlreadyImportedError(Exception):
    pass


def previous_import(db: Session, content: bytes) -> ImportBatch | None:
    """The last import of this exact file, if there was one."""
    sha256 = hashlib.sha256(content).hexdigest()
    return db.execute(
        select(ImportBatch)
        .where(ImportBatch.source == IMPORT_SOURCE, ImportBatch.file_sha256 == sha256)
        .order_by(ImportBatch.id.desc())
    ).scalars().first()


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment else None


def serialize_batch(batch: ImportBatch) -> dict:
    return {
        "id": batch.id,
        "source": batch.source,
        "filename": batch.filename,
        "file_sha256": batch.file_sha256,
        "imported_at": _iso(batch.imported_at),
        "rows_in_file": batch.rows_in_file,
        "rows_used": batch.rows_used,
        "rows_left_out": batch.rows_left_out,
        "surveys_new": batch.records_new,
        "surveys_unchanged": batch.records_unchanged,
        "surveys_changed": batch.records_changed,
        "surveys_missing": batch.records_missing,
        "visits_added": batch.visits_added,
        "visits_updated": batch.visits_updated,
        "calls_added": batch.calls_added,
    }


def _summary(outcome: ImportOutcome, previous: ImportBatch | None) -> dict:
    batch = serialize_batch(outcome.batch)
    return {
        **{k: v for k, v in batch.items() if k not in ("id", "imported_at")},
        "new_accounts": outcome.new_account_count,
        "new_agent_codes": outcome.new_agent_codes,
        "already_imported_at": _iso(previous.imported_at) if previous else None,
        "problems": [{"line": p.line, "severity": p.severity, "message": p.message} for p in outcome.row_problems],
    }


def _locked(run):
    if not _import_lock.acquire(blocking=False):
        raise ImportBusyError("Another import is running -- try again when it finishes")
    try:
        return run()
    finally:
        _import_lock.release()


def preview_upload(db: Session, filename: str, content: bytes) -> dict:
    """What applying this file would do. Nothing is saved."""

    def run() -> dict:
        previous = previous_import(db, content)
        try:
            return _summary(run_import(db, filename, content, geocode=False), previous)
        finally:
            db.rollback()

    return _locked(run)


def apply_upload(db: Session, filename: str, content: bytes) -> dict:
    """Import the file and save it, all or nothing. An exact copy of a file
    that was already imported is refused -- it can't change anything, and
    refusing it keeps the history free of accidental double uploads."""

    def run() -> dict:
        previous = previous_import(db, content)
        if previous is not None:
            raise AlreadyImportedError(
                f"This exact file was already imported on {previous.imported_at:%Y-%m-%d %H:%M} (import {previous.id})"
            )
        try:
            outcome = run_import(db, filename, content)
            db.commit()
        except Exception:
            db.rollback()
            raise
        return {"batch_id": outcome.batch.id, **_summary(outcome, None)}

    return _locked(run)


def list_imports(db: Session) -> list[dict]:
    """Import history, newest first."""
    batches = db.execute(select(ImportBatch).order_by(ImportBatch.id.desc())).scalars().all()
    return [serialize_batch(b) for b in batches]


def import_problems(db: Session, batch_id: int) -> list[dict] | None:
    """The rows one import left out or noted, with their cells as the file
    had them. None if there's no such import."""
    batch = db.get(ImportBatch, batch_id)
    if batch is None:
        return None
    return [
        {"line": p.line, "severity": p.severity, "message": p.message, "raw_cells": p.raw_cells}
        for p in batch.problems
    ]
