"""Document management for HR: employee documents (verification queue, versions, expiry) and company policies."""

from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Query, Response, UploadFile, status

from app.api.deps import HRUser
from app.core.config import settings
from app.core.database import MongoDatabase
from app.schemas.documents import (
    ArchiveRequest,
    DocumentPage,
    DocumentRead,
    DocumentReview,
    DocumentSummary,
    DocumentType,
    PolicyAcknowledgementPage,
    PolicyCategory,
    PolicyPage,
    PolicyRead,
)
from app.services import documents as service

router = APIRouter()
policies_router = APIRouter()


def read_upload(file: UploadFile) -> bytes:
    """Read at most one byte past the limit, so an oversized upload is refused without loading all of it."""
    return file.file.read(settings.max_document_size_bytes + 1)


def file_response(file: dict, content: bytes) -> Response:
    ascii_name = file["original_name"].encode("ascii", "ignore").decode().replace('"', "") or "document"
    return Response(content=content, media_type=file["content_type"], headers={
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(file['original_name'])}",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    })


# --- Employee documents (static routes before /{document_id}) -------------------------------------

@router.get("/types", response_model=list[DocumentType])
def document_types(user: HRUser) -> list[DocumentType]:
    return service.document_types(user)


@router.get("/summary", response_model=DocumentSummary)
def summary(db: MongoDatabase, user: HRUser) -> DocumentSummary:
    return service.summary(db, user)


@router.get("", response_model=DocumentPage)
def list_documents(
    db: MongoDatabase, user: HRUser,
    employee_id: str | None = None,
    status_filter: str | None = Query(default=None, alias="status", pattern="^(current|all|pending|verified|rejected|superseded|archived)$"),
    type: str | None = Query(default=None, max_length=20),
    q: str | None = Query(default=None, max_length=100),
    expiring_within: int | None = Query(default=None, ge=0, le=365),
    page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100),
) -> DocumentPage:
    return service.list_documents(db, user, employee_id=employee_id, status=status_filter, type_code=type, q=q,
                                  expiring_within=expiring_within, page=page, page_size=page_size)


@router.post("/employees/{employee_id}", response_model=DocumentRead, status_code=status.HTTP_201_CREATED)
def upload_for_employee(
    employee_id: str, db: MongoDatabase, user: HRUser,
    type: str = Form(max_length=20), title: str | None = Form(default=None, max_length=200),
    issued_on: date | None = Form(default=None), expires_on: date | None = Form(default=None),
    replaces_id: str | None = Form(default=None, max_length=64), file: UploadFile = File(...),
) -> DocumentRead:
    return service.upload(db, user, employee_id=employee_id, type_code=type, title=title, issued_on=issued_on,
                          expires_on=expires_on, replaces_id=replaces_id or None, filename=file.filename,
                          content=read_upload(file), by_employee=False)


@router.get("/{document_id}", response_model=DocumentRead)
def get_document(document_id: str, db: MongoDatabase, user: HRUser) -> DocumentRead:
    return service.get_document(db, user, document_id)


@router.get("/{document_id}/versions", response_model=list[DocumentRead])
def document_versions(document_id: str, db: MongoDatabase, user: HRUser) -> list[DocumentRead]:
    return service.versions(db, user, document_id)


@router.get("/{document_id}/download")
def download(document_id: str, db: MongoDatabase, user: HRUser) -> Response:
    return file_response(*service.download(db, user, document_id))


@router.post("/{document_id}/review", response_model=DocumentRead)
def review(document_id: str, data: DocumentReview, db: MongoDatabase, user: HRUser) -> DocumentRead:
    return service.review(db, user, document_id, data.decision, data.note)


@router.post("/{document_id}/archive", response_model=DocumentRead)
def archive(document_id: str, data: ArchiveRequest, db: MongoDatabase, user: HRUser) -> DocumentRead:
    return service.archive(db, user, document_id, data.reason)


# --- Company policies -----------------------------------------------------------------------------

@policies_router.get("", response_model=PolicyPage)
def list_policies(
    db: MongoDatabase, user: HRUser, include_archived: bool = False,
    page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100),
) -> PolicyPage:
    items, total = service.list_policies(db, include_archived=include_archived, page=page, page_size=page_size)
    return PolicyPage(items=items, total=total, page=page, page_size=page_size)


@policies_router.post("", response_model=PolicyRead, status_code=status.HTTP_201_CREATED)
def publish_policy(
    db: MongoDatabase, user: HRUser,
    title: str = Form(min_length=3, max_length=200), category: PolicyCategory = Form("policy"),
    description: str | None = Form(default=None, max_length=1000), version_label: str | None = Form(default=None, max_length=40),
    requires_acknowledgement: str | None = Form(default=None, max_length=5), file: UploadFile = File(...),
) -> PolicyRead:
    return service.publish_policy(db, user, title=title, category=category, description=description, version_label=version_label,
                                  # Text, not bool: FastAPI reads an absent bool form field as False (checkbox style).
                                  requires_acknowledgement=(requires_acknowledgement or "true").lower() not in ("false", "0", "off", "no"),
                                  filename=file.filename, content=read_upload(file))


@policies_router.get("/{policy_id}/acknowledgements", response_model=PolicyAcknowledgementPage)
def acknowledgements(
    policy_id: str, db: MongoDatabase, user: HRUser, acknowledged: bool = False,
    page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100),
) -> PolicyAcknowledgementPage:
    return service.policy_acknowledgements(db, policy_id, acknowledged=acknowledged, page=page, page_size=page_size)


@policies_router.get("/{policy_id}/download")
def download_policy(policy_id: str, db: MongoDatabase, user: HRUser) -> Response:
    return file_response(*service.policy_file(db, user, policy_id, employee_view=False))


@policies_router.post("/{policy_id}/archive", status_code=status.HTTP_204_NO_CONTENT)
def archive_policy(policy_id: str, db: MongoDatabase, user: HRUser) -> None:
    service.archive_policy(db, user, policy_id)
