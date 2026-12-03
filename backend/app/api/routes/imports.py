import base64
import binascii
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.access import require_data_imports
from app.db.base import get_db
from app.db.import_quickbooks import QuickBooksFileError
from app.db.mobisoft_reader import MobisoftFileError
from app.db.survey_changes import NoChangeToDecideError, SurveyNotFoundError
from app.services.grade_history import import_grade_changes
from app.services.mobisoft_upload import (
    MAX_UPLOAD_BYTES,
    AlreadyImportedError,
    ImportBusyError,
    accept_survey,
    apply_upload,
    import_problems,
    list_imports,
    preview_upload,
    reject_survey,
    surveys_for_review,
)
from app.services.quickbooks_upload import apply_quickbooks_upload, preview_quickbooks_upload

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


@router.post("/imports/mobisoft/preview", dependencies=[Depends(require_data_imports)])
def preview_mobisoft(body: MobisoftUpload, db: Session = Depends(get_db)) -> dict:
    """What importing this Mobisoft export would change. Saves nothing."""
    return _run(preview_upload, db, body)


@router.post("/imports/mobisoft/apply", dependencies=[Depends(require_data_imports)])
def apply_mobisoft(body: MobisoftUpload, db: Session = Depends(get_db)) -> dict:
    """Import the export, all or nothing. 409 if this exact file was
    already imported or another import is running."""
    return _run(apply_upload, db, body)


def _run_quickbooks(action, db: Session, body: MobisoftUpload) -> dict:
    content = _decode(body)
    try:
        return action(db, body.filename, content)
    except QuickBooksFileError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ImportBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/imports/quickbooks/preview", dependencies=[Depends(require_data_imports)])
def preview_quickbooks(body: MobisoftUpload, db: Session = Depends(get_db)) -> dict:
    """What importing this QuickBooks Sales by Customer Summary would
    change. Saves nothing."""
    return _run_quickbooks(preview_quickbooks_upload, db, body)


@router.post("/imports/quickbooks/apply", dependencies=[Depends(require_data_imports)])
def apply_quickbooks(body: MobisoftUpload, db: Session = Depends(get_db)) -> dict:
    """Import the export, all or nothing, and record the grade changes it
    causes. 409 if another import is running."""
    return _run_quickbooks(apply_quickbooks_upload, db, body)


@router.get("/imports")
def get_imports(db: Session = Depends(get_db)) -> list[dict]:
    """Import history, newest first."""
    return list_imports(db)


@router.get("/imports/mobisoft/surveys")
def get_surveys_for_review(
    status: Literal["changed", "rejected", "missing"], db: Session = Depends(get_db)
) -> list[dict]:
    """Surveys whose latest export differs from what's stored (changed),
    such changes that were turned down (rejected), or surveys no longer in
    the export (missing)."""
    return surveys_for_review(db, status)


def _decide(action, db: Session, survey_id: str) -> dict:
    try:
        return action(db, survey_id)
    except SurveyNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (NoChangeToDecideError, ImportBusyError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/imports/mobisoft/surveys/{survey_id}/accept", dependencies=[Depends(require_data_imports)])
def post_accept_survey(survey_id: str, db: Session = Depends(get_db)) -> dict:
    """Apply the new values Mobisoft has for this survey; its visits (old
    and new day) or call are recomputed. Returns what changed."""
    return _decide(accept_survey, db, survey_id)


@router.post("/imports/mobisoft/surveys/{survey_id}/reject", dependencies=[Depends(require_data_imports)])
def post_reject_survey(survey_id: str, db: Session = Depends(get_db)) -> dict:
    """Keep the values the app has; the same change won't be flagged again."""
    return _decide(reject_survey, db, survey_id)


@router.get("/imports/{batch_id}/problems")
def get_import_problems(batch_id: int, db: Session = Depends(get_db)) -> list[dict]:
    problems = import_problems(db, batch_id)
    if problems is None:
        raise HTTPException(status_code=404, detail="Import not found")
    return problems


@router.get("/imports/{batch_id}/grade-changes")
def get_import_grade_changes(batch_id: int, db: Session = Depends(get_db)) -> dict:
    """The grade changes one import recorded, drops first, and how many
    accounts it graded for the first time."""
    changes = import_grade_changes(db, batch_id)
    if changes is None:
        raise HTTPException(status_code=404, detail="Import not found")
    return changes
