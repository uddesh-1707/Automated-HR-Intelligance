"""Document management (proposal feature 8): employee documents with verification and versions, company policies."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

DocumentStatus = Literal["pending", "verified", "rejected", "superseded", "archived"]
PolicyCategory = Literal["handbook", "policy", "form", "other"]


class DocumentType(BaseModel):
    code: str
    name: str
    sensitive: bool  # identity, bank and pay (offer letter, contract) documents: admin-only on the HR side
    has_expiry: bool  # e.g. passport, visa, contract
    employee_can_upload: bool


# Fixed list (not admin-editable yet). Codes are stored on each document, so never rename one.
DOCUMENT_TYPES: dict[str, DocumentType] = {
    item.code: item for item in [
        DocumentType(code="ID_PROOF", name="Identity proof (Aadhaar, passport, voter ID)", sensitive=True, has_expiry=True, employee_can_upload=True),
        DocumentType(code="PAN", name="PAN card", sensitive=True, has_expiry=False, employee_can_upload=True),
        DocumentType(code="BANK", name="Bank proof (cancelled cheque or statement)", sensitive=True, has_expiry=False, employee_can_upload=True),
        DocumentType(code="ADDRESS", name="Address proof", sensitive=False, has_expiry=True, employee_can_upload=True),
        DocumentType(code="EDUCATION", name="Education certificate", sensitive=False, has_expiry=False, employee_can_upload=True),
        DocumentType(code="EXPERIENCE", name="Previous employment letter", sensitive=False, has_expiry=False, employee_can_upload=True),
        DocumentType(code="WORK_PERMIT", name="Visa or work permit", sensitive=False, has_expiry=True, employee_can_upload=True),
        DocumentType(code="OFFER_LETTER", name="Offer or appointment letter", sensitive=True, has_expiry=False, employee_can_upload=False),
        DocumentType(code="CONTRACT", name="Employment contract or agreement", sensitive=True, has_expiry=True, employee_can_upload=False),
        DocumentType(code="OTHER", name="Other", sensitive=False, has_expiry=True, employee_can_upload=True),
    ]
}


class FileInfo(BaseModel):
    original_name: str
    content_type: str
    size: int


class PersonRef(BaseModel):
    id: str
    employee_code: str
    full_name: str


class DocumentRead(BaseModel):
    id: str
    group_id: str  # every version of the same document shares this
    version: int
    employee: PersonRef
    type: DocumentType
    title: str
    file: FileInfo
    status: DocumentStatus
    issued_on: date | None = None
    expires_on: date | None = None
    replaces_id: str | None = None
    uploaded_by: str | None = None  # email
    uploaded_by_employee: bool  # the employee uploaded it themselves (needs HR verification)
    uploaded_at: datetime
    review_note: str | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    archived_reason: str | None = None


class DocumentPage(BaseModel):
    items: list[DocumentRead]
    total: int
    page: int
    page_size: int


class DocumentSummary(BaseModel):
    pending_verification: int
    expiring_soon: int  # current documents that expire in the next 30 days
    expired: int


class DocumentReview(BaseModel):
    decision: Literal["verify", "reject"]
    note: str | None = Field(default=None, max_length=500)


class ArchiveRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class PolicyRead(BaseModel):
    id: str
    title: str
    category: PolicyCategory
    description: str | None = None
    version_label: str | None = None
    file: FileInfo
    requires_acknowledgement: bool
    status: Literal["active", "archived"]
    published_by: str | None = None
    published_at: datetime
    acknowledged_count: int | None = None  # HR view
    audience_count: int | None = None  # HR view: current employees expected to acknowledge
    acknowledged_at: datetime | None = None  # employee view: when *they* acknowledged


class PolicyPage(BaseModel):
    items: list[PolicyRead]
    total: int
    page: int
    page_size: int


class PolicyAcknowledgementRow(BaseModel):
    employee: PersonRef
    department_name: str | None = None
    acknowledged_at: datetime | None = None


class PolicyAcknowledgementPage(BaseModel):
    items: list[PolicyAcknowledgementRow]
    total: int
    page: int
    page_size: int
