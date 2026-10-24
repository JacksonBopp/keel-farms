"""Compare an import against the records already stored for that source.

Every Mobisoft export is the full history (AGENTS D13), so each upload is
checked record by record (for Mobisoft: survey by survey, keyed by DocNum)
against what's stored:

- a record seen for the first time is stored ("new");
- a stored record with the same values is left alone ("unchanged");
- a stored record with different values is NOT overwritten: the new values
  are held in pending_field_values for a person to review ("changed");
- a stored record the file no longer contains is flagged, never deleted
  ("missing" -- possibly deleted in the source system).

A missing record that comes back is active again, and a changed record whose
upload agrees with the stored values again is cleared. A change a person
rejected isn't flagged again while uploads keep carrying the same values
("unchanged"); a different change is. A batch's records_missing counts
records newly flagged by that import.
"""

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ImportBatch, SourceRow, SourceRowStatus


@dataclass(frozen=True)
class IncomingRow:
    """One record of the upload -- for Mobisoft, one survey."""

    row_key: str
    field_values: dict  # parsed fields -- what comparisons use
    raw_cells: list[dict]  # each file row's cell text, for showing a person


@dataclass
class Reconciliation:
    new: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    reappeared: list[str] = field(default_factory=list)


def is_held(existing: SourceRow | None, incoming: IncomingRow) -> bool:
    """True if reconcile() holds this record's values for review instead of
    using them: it's stored with different values, and isn't a change a
    person already rejected."""
    if existing is None or incoming.field_values == existing.field_values:
        return False
    rejected = existing.status == SourceRowStatus.REJECTED.value
    return not (rejected and incoming.field_values == existing.pending_field_values)


def held_keys(db: Session, source: str, incoming: list[IncomingRow]) -> set[str]:
    """The incoming records reconcile() would hold for review -- so an
    importer can leave them out of anything it builds (accounts, reps)."""
    stored = {r.row_key: r for r in db.execute(select(SourceRow).where(SourceRow.source == source)).scalars()}
    return {row.row_key for row in incoming if is_held(stored.get(row.row_key), row)}


def reconcile(
    db: Session, source: str, batch: ImportBatch, incoming: list[IncomingRow], keys_in_file: set[str]
) -> Reconciliation:
    """Store/flag records for one import. keys_in_file is every record key
    the file contained, including records the importer chose not to use -- a
    record that is present but unused isn't "missing". Also sets the batch's
    records_new / records_unchanged / records_changed / records_missing.
    """
    stored = {r.row_key: r for r in db.execute(select(SourceRow).where(SourceRow.source == source)).scalars()}
    result = Reconciliation()

    for row in incoming:
        existing = stored.get(row.row_key)
        if existing is None:
            db.add(
                SourceRow(
                    source=source,
                    row_key=row.row_key,
                    status=SourceRowStatus.ACTIVE.value,
                    field_values=row.field_values,
                    raw_cells=row.raw_cells,
                    first_batch_id=batch.id,
                    last_seen_batch_id=batch.id,
                )
            )
            result.new.append(row.row_key)
            continue

        existing.last_seen_batch_id = batch.id
        if existing.status == SourceRowStatus.MISSING.value:
            result.reappeared.append(row.row_key)
        if row.field_values == existing.field_values:
            existing.status = SourceRowStatus.ACTIVE.value
            existing.pending_field_values = existing.pending_raw_cells = None
            result.unchanged.append(row.row_key)
        elif not is_held(existing, row):  # the same change a person rejected
            result.unchanged.append(row.row_key)
        else:
            existing.status = SourceRowStatus.CHANGED.value
            existing.pending_field_values, existing.pending_raw_cells = row.field_values, row.raw_cells
            result.changed.append(row.row_key)

    for key, existing in stored.items():
        if key not in keys_in_file and existing.status != SourceRowStatus.MISSING.value:
            existing.status = SourceRowStatus.MISSING.value
            result.missing.append(key)

    batch.records_new = len(result.new)
    batch.records_unchanged = len(result.unchanged)
    batch.records_changed = len(result.changed)
    batch.records_missing = len(result.missing)
    return result
