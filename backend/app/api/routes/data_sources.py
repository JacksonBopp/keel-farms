from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.db.models import DataSource, DataSourceKind
from app.services.data_sources import refresh_data_source

router = APIRouter()


class DataSourceCreate(BaseModel):
    name: str
    kind: DataSourceKind


class DataSourceUpdate(BaseModel):
    enabled: bool


class CsvUploadBody(BaseModel):
    # Plain text in a JSON body rather than multipart/form-data -- avoids
    # an extra dependency (python-multipart) for what's expected to be a
    # small file (a business list, not a data warehouse export). The
    # frontend reads the file client-side (FileReader) and sends its
    # text content here.
    content: str


def _serialize(source: DataSource) -> dict:
    return {
        "id": source.id,
        "name": source.name,
        "kind": source.kind.value,
        "enabled": source.enabled,
        "has_uploaded_file": bool(source.uploaded_content),
        "last_refreshed_at": source.last_refreshed_at.isoformat() if source.last_refreshed_at else None,
        "last_refresh_status": source.last_refresh_status,
        "last_refresh_message": source.last_refresh_message,
    }


def _get_or_404(db: Session, source_id: int) -> DataSource:
    source = db.get(DataSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Data source not found.")
    return source


@router.get("/data-sources")
def list_data_sources(db: Session = Depends(get_db)) -> list[dict]:
    sources = db.execute(select(DataSource)).scalars().all()
    return [_serialize(s) for s in sources]


@router.post("/data-sources", status_code=201)
def create_data_source(body: DataSourceCreate, db: Session = Depends(get_db)) -> dict:
    source = DataSource(name=body.name, kind=body.kind)
    db.add(source)
    db.commit()
    db.refresh(source)
    return _serialize(source)


@router.delete("/data-sources/{source_id}", status_code=204)
def delete_data_source(source_id: int, db: Session = Depends(get_db)) -> None:
    source = _get_or_404(db, source_id)
    db.delete(source)
    db.commit()


@router.patch("/data-sources/{source_id}")
def update_data_source(source_id: int, body: DataSourceUpdate, db: Session = Depends(get_db)) -> dict:
    source = _get_or_404(db, source_id)
    source.enabled = body.enabled
    db.commit()
    db.refresh(source)
    return _serialize(source)


@router.post("/data-sources/{source_id}/upload")
def upload_csv(source_id: int, body: CsvUploadBody, db: Session = Depends(get_db)) -> dict:
    source = _get_or_404(db, source_id)
    if source.kind != DataSourceKind.CSV_UPLOAD:
        raise HTTPException(status_code=400, detail="This data source is not a CSV upload source.")
    source.uploaded_content = body.content
    db.commit()
    db.refresh(source)
    return _serialize(source)


@router.post("/data-sources/{source_id}/refresh")
def refresh_source(source_id: int, db: Session = Depends(get_db)) -> dict:
    source = _get_or_404(db, source_id)
    if not source.enabled:
        raise HTTPException(status_code=400, detail="This data source is disabled.")
    stats = refresh_data_source(db, source)
    return {"source": _serialize(source), "stats": stats}
