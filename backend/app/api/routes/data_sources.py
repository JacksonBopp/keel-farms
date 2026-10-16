import csv
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.access import require_data_imports
from app.db import import_route_snapshot
from app.db.base import Base, get_db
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


class RouteImportBody(CsvUploadBody):
    filename: str = "route-export.csv"
    approve: bool = False


class RefreshBody(BaseModel):
    approve: bool = False


def _serialize(source: DataSource) -> dict:
    upload_type = None
    if source.kind == DataSourceKind.CSV_UPLOAD and source.uploaded_content:
        upload_type = "route_sheet" if import_route_snapshot.is_route_sheet_content(source.uploaded_content) else "prospect_csv"
    return {
        "id": source.id,
        "name": source.name,
        "kind": source.kind.value,
        "enabled": source.enabled,
        "has_uploaded_file": bool(source.uploaded_content),
        "last_refreshed_at": source.last_refreshed_at.isoformat() if source.last_refreshed_at else None,
        "last_refresh_status": source.last_refresh_status,
        "last_refresh_message": source.last_refresh_message,
        "upload_type": upload_type,
    }


def _get_or_404(db: Session, source_id: int) -> DataSource:
    source = db.get(DataSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Data source not found.")
    return source


def _route_upload_path(directory: Path, body: RouteImportBody) -> Path:
    filename = Path(body.filename).name or "route-export.csv"
    path = directory / filename
    if len(body.content.encode("utf-8")) > 5_000_000:
        raise HTTPException(status_code=413, detail="Route CSV is larger than the 5 MB upload limit.")
    path.write_text(body.content, encoding="utf-8-sig")
    return path


def _route_review_report(body: RouteImportBody, db: Session) -> dict:
    with tempfile.TemporaryDirectory() as directory:
        path = _route_upload_path(Path(directory), body)
        report = import_route_snapshot.inspect_snapshot(path)
        if report["is_route_sheet"] and not report["missing_columns"]:
            report["change_summary"] = import_route_snapshot.preview_snapshot(path, db)
    report["filename"] = Path(body.filename).name or "route-export.csv"
    report.pop("path", None)
    return report


@router.post("/route-import/preview", dependencies=[Depends(require_data_imports)])
def preview_route_import(body: RouteImportBody, db: Session = Depends(get_db)) -> dict:
    return _route_review_report(body, db)


@router.post("/route-import/apply", dependencies=[Depends(require_data_imports)])
def apply_route_import(body: RouteImportBody, db: Session = Depends(get_db)) -> dict:
    with tempfile.TemporaryDirectory() as directory:
        source = _route_upload_path(Path(directory), body)
        report = import_route_snapshot.inspect_snapshot(source)
        report["filename"] = Path(body.filename).name or "route-export.csv"
        report.pop("path", None)
        if report["missing_columns"]:
            raise HTTPException(status_code=400, detail={"message": "A required route-sheet column is missing.", "report": report})
        if not body.approve:
            raise HTTPException(status_code=409, detail={"message": "Manager approval is required before importing this route sheet.", "report": report})

        Base.metadata.create_all(bind=db.get_bind())
        review_path = Path(directory) / "import-review.csv"
        stats = dict(import_route_snapshot.import_snapshot(source, db, review_path=review_path))
        review_items: list[dict[str, str]] = []
        if review_path.exists():
            with review_path.open(encoding="utf-8", newline="") as handle:
                review_items = list(csv.DictReader(handle))
        stats.pop("review_file", None)

    return {"format": report, "stats": stats, "review_items": review_items}


@router.get("/data-sources")
def list_data_sources(db: Session = Depends(get_db)) -> list[dict]:
    sources = db.execute(select(DataSource)).scalars().all()
    return [_serialize(s) for s in sources]


@router.post("/data-sources", status_code=201, dependencies=[Depends(require_data_imports)])
def create_data_source(body: DataSourceCreate, db: Session = Depends(get_db)) -> dict:
    source = DataSource(name=body.name, kind=body.kind)
    db.add(source)
    db.commit()
    db.refresh(source)
    return _serialize(source)


@router.delete("/data-sources/{source_id}", status_code=204, dependencies=[Depends(require_data_imports)])
def delete_data_source(source_id: int, db: Session = Depends(get_db)) -> None:
    source = _get_or_404(db, source_id)
    db.delete(source)
    db.commit()


@router.patch("/data-sources/{source_id}", dependencies=[Depends(require_data_imports)])
def update_data_source(source_id: int, body: DataSourceUpdate, db: Session = Depends(get_db)) -> dict:
    source = _get_or_404(db, source_id)
    source.enabled = body.enabled
    db.commit()
    db.refresh(source)
    return _serialize(source)


@router.post("/data-sources/{source_id}/upload", dependencies=[Depends(require_data_imports)])
def upload_csv(source_id: int, body: CsvUploadBody, db: Session = Depends(get_db)) -> dict:
    source = _get_or_404(db, source_id)
    if source.kind != DataSourceKind.CSV_UPLOAD:
        raise HTTPException(status_code=400, detail="This data source is not a CSV upload source.")
    source.uploaded_content = body.content
    source.last_refresh_status = None
    source.last_refresh_message = None
    db.commit()
    db.refresh(source)
    return _serialize(source)


@router.post("/data-sources/{source_id}/refresh", dependencies=[Depends(require_data_imports)])
def refresh_source(source_id: int, body: RefreshBody = RefreshBody(), db: Session = Depends(get_db)) -> dict:
    source = _get_or_404(db, source_id)
    if not source.enabled:
        raise HTTPException(status_code=400, detail="This data source is disabled.")
    stats = refresh_data_source(db, source, approve=body.approve)
    return {"source": _serialize(source), "stats": stats}
