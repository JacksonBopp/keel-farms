"""Comparing a full-history import with the rows already stored (AGENTS D13):
new rows are stored, identical rows left alone, different rows held for
review, and rows the export no longer has flagged -- never overwritten or
deleted.
"""

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import ImportBatch, SourceRow
from app.db.source_rows import IncomingRow, reconcile

SOURCE = "mobisoft_surveys"


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _batch(db) -> ImportBatch:
    batch = ImportBatch(
        source=SOURCE, filename="export.csv", file_sha256="0" * 64,
        rows_in_file=0, rows_used=0, rows_left_out=0, visits_added=0,
    )
    db.add(batch)
    db.flush()
    return batch


def _row(key: str, amount: float = 100.0) -> IncomingRow:
    return IncomingRow(key, {"invoice_amount": amount}, [{"InvocieAmount": str(amount)}])


def _import(db, rows: list[IncomingRow], keys_in_file: set[str] | None = None):
    batch = _batch(db)
    result = reconcile(db, SOURCE, batch, rows, keys_in_file if keys_in_file is not None else {r.row_key for r in rows})
    db.commit()
    return batch, result


def _stored(db) -> dict[str, SourceRow]:
    return {r.row_key: r for r in db.execute(select(SourceRow)).scalars()}


def test_first_import_stores_every_row_as_new(db_session):
    batch, result = _import(db_session, [_row("5001"), _row("5002")])

    assert result.new == ["5001", "5002"]
    assert (batch.records_new, batch.records_unchanged, batch.records_changed, batch.records_missing) == (2, 0, 0, 0)
    stored = _stored(db_session)
    assert stored["5001"].status == "active"
    assert stored["5001"].first_batch_id == stored["5001"].last_seen_batch_id == batch.id


def test_reimporting_the_same_rows_changes_nothing(db_session):
    _import(db_session, [_row("5001"), _row("5002")])
    batch, result = _import(db_session, [_row("5001"), _row("5002")])

    assert result.unchanged == ["5001", "5002"] and result.new == []
    assert _stored(db_session)["5001"].last_seen_batch_id == batch.id


def test_a_changed_row_is_held_for_review_not_overwritten(db_session):
    _import(db_session, [_row("5002", 100.0)])
    batch, result = _import(db_session, [_row("5002", 120.0)])

    assert result.changed == ["5002"]
    assert batch.records_changed == 1
    row = _stored(db_session)["5002"]
    assert row.status == "changed"
    assert row.field_values == {"invoice_amount": 100.0}  # still the stored value
    assert row.pending_field_values == {"invoice_amount": 120.0}
    assert row.pending_raw_cells == [{"InvocieAmount": "120.0"}]


def test_an_upload_that_agrees_again_clears_the_pending_change(db_session):
    _import(db_session, [_row("5002", 100.0)])
    _import(db_session, [_row("5002", 120.0)])
    _, result = _import(db_session, [_row("5002", 100.0)])

    row = _stored(db_session)["5002"]
    assert result.unchanged == ["5002"]
    assert (row.status, row.pending_field_values, row.pending_raw_cells) == ("active", None, None)


def test_a_row_the_export_no_longer_has_is_flagged_not_deleted(db_session):
    _import(db_session, [_row("5001"), _row("5002")])
    batch, result = _import(db_session, [_row("5001")])

    assert result.missing == ["5002"]
    assert batch.records_missing == 1
    assert _stored(db_session)["5002"].status == "missing"  # still stored

    # Flagged once: a later import that still lacks it doesn't count it again.
    batch, result = _import(db_session, [_row("5001")])
    assert result.missing == [] and batch.records_missing == 0


def test_a_missing_row_that_comes_back_is_active_again(db_session):
    _import(db_session, [_row("5001"), _row("5002")])
    _import(db_session, [_row("5001")])
    _, result = _import(db_session, [_row("5001"), _row("5002")])

    assert result.reappeared == ["5002"]
    assert _stored(db_session)["5002"].status == "active"


def test_a_row_in_the_file_but_not_used_is_not_missing(db_session):
    """E.g. a row from an agent code the importer doesn't know yet."""
    _import(db_session, [_row("5001"), _row("5002")])
    _, result = _import(db_session, [_row("5001")], keys_in_file={"5001", "5002"})

    assert result.missing == []
    assert _stored(db_session)["5002"].status == "active"


def test_other_sources_are_left_alone(db_session):
    other = SourceRow(
        source="quickbooks", row_key="1", status="active", field_values={}, raw_cells=[],
        first_batch_id=_batch(db_session).id, last_seen_batch_id=1,
    )
    db_session.add(other)
    db_session.commit()

    _, result = _import(db_session, [_row("5005")])

    assert result.new == ["5005"] and result.missing == []
    assert db_session.get(SourceRow, other.id).status == "active"
