import base64
import binascii
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.db.mobisoft_reader import MobisoftFileError
from app.services.mobisoft_upload import (
    MAX_UPLOAD_BYTES,
    AlreadyImportedError,
    ImportBusyError,
    apply_upload,
    import_problems,
    list_imports,
    preview_upload,
    surveys_for_review,
)

router = APIRouter()


class MobisoftUpload(BaseModel):
    filename: str
    # The file's bytes, base64-encoded: the export is usually .xlsx, which
    # isn't text, and JSON keeps this in line with the other upload routes.
    content_base64: str


def _decode(body: MobisoftUpload) -> bytes:
    try:
        content = base64.b64decode(body.content_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=422, detail="content_base64 isn't valid base64") from exc
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"The file is larger than the {MAX_UPLOAD_BYTES // 1_000_000} MB limit")
    return content


def _run(action, db: Session, body: MobisoftUpload) -> dict:
    content = _decode(body)
    try:
        return action(db, body.filename, content)
    except MobisoftFileError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (ImportBusyError, AlreadyImportedError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/imports/mobisoft/preview")
def preview_mobisoft(body: MobisoftUpload, db: Session = Depends(get_db)) -> dict:
    """What importing this Mobisoft export would change. Saves nothing."""
    return _run(preview_upload, db, body)


@router.post("/imports/mobisoft/apply")
def apply_mobisoft(body: MobisoftUpload, db: Session = Depends(get_db)) -> dict:
    """Import the export, all or nothing. 409 if this exact file was
    already imported or another import is running."""
    return _run(apply_upload, db, body)


@router.get("/imports")
def get_imports(db: Session = Depends(get_db)) -> list[dict]:
    """Import history, newest first."""
    return list_imports(db)


@router.get("/imports/mobisoft/surveys")
def get_surveys_for_review(status: Literal["changed", "missing"], db: Session = Depends(get_db)) -> list[dict]:
    """Surveys whose latest export differs from what's stored (changed), or
    that are no longer in the export (missing)."""
    return surveys_for_review(db, status)


@router.get("/imports/{batch_id}/problems")
def get_import_problems(batch_id: int, db: Session = Depends(get_db)) -> list[dict]:
    problems = import_problems(db, batch_id)
    if problems is None:
        raise HTTPException(status_code=404, detail="Import not found")
    return problems
