"""Document management (proposal feature 8).

Employee documents:
- HR uploads are verified straight away. An employee's own upload is *pending* until HR verifies or rejects it.
- A new version of a document "replaces" an earlier one (same ``group_id``, next ``version``). The earlier version
  is *superseded* only when the new one is verified, so a verified ID proof stays valid while its replacement waits.
- Identity and bank documents are admin-only on the HR side (``can_view_sensitive_documents``), like salary.
  Employees always see their own.
- Nothing is hard-deleted: documents are archived with a reason. Files stay on disk.

Company policies: HR publishes a file; current employees acknowledge it once; HR sees who has not.

Files live in ``settings.document_storage_dir`` under random names. They are only ever sent through the download
endpoints (as attachments, ``nosniff``), and every download is audited.
"""

import hashlib
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from app.core.config import settings
from app.models import (
    AUDIT_LOGS,
    DEPARTMENTS,
    EMPLOYEE_DOCUMENTS,
    EMPLOYEES,
    POLICIES,
    POLICY_ACKNOWLEDGEMENTS,
    USERS,
    new_id,
)
from app.schemas.documents import (
    DOCUMENT_TYPES,
    DocumentPage,
    DocumentRead,
    DocumentSummary,
    DocumentType,
    FileInfo,
    PersonRef,
    PolicyAcknowledgementPage,
    PolicyAcknowledgementRow,
    PolicyRead,
)
from app.security import can_view_sensitive_documents
from app.services.attendance import today_ist
from app.services.employees import CURRENT_STATUSES, own_employee_record

# extension -> (content type, magic bytes the file must start with)
ALLOWED_FILES = {
    ".pdf": ("application/pdf", (b"%PDF-",)),
    ".png": ("image/png", (b"\x89PNG\r\n\x1a\n",)),
    ".jpg": ("image/jpeg", (b"\xff\xd8\xff",)),
    ".jpeg": ("image/jpeg", (b"\xff\xd8\xff",)),
    ".docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", (b"PK\x03\x04",)),
}
CURRENT = ("pending", "verified", "rejected")  # statuses of documents that are still "live"
EXPIRY_WINDOW_DAYS = 30


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _audit(db: Database, event: str, user: dict, **extra) -> None:
    db[AUDIT_LOGS].insert_one({"event": event, "user_id": user["_id"], "created_at": _now(), **extra})


# --- Files ----------------------------------------------------------------------------------------

def _clean_filename(filename: str | None) -> str:
    name = Path((filename or "").replace("\\", "/")).name  # drop any client-side path
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip() or "document"
    return name[-150:]


def validate_file(filename: str | None, content: bytes) -> tuple[str, str, str]:
    """Return (clean original name, extension, content type) or raise 413/415. The client's content type is ignored."""
    original = _clean_filename(filename)
    extension = Path(original).suffix.lower()
    if extension not in ALLOWED_FILES:
        raise HTTPException(status_code=415, detail="Upload a PDF, PNG, JPG or DOCX file.")
    if not content:
        raise HTTPException(status_code=422, detail="The file is empty.")
    if len(content) > settings.max_document_size_bytes:
        limit = settings.max_document_size_bytes // (1024 * 1024)
        raise HTTPException(status_code=413, detail=f"Files can be at most {limit} MB.")
    content_type, signatures = ALLOWED_FILES[extension]
    if not content.startswith(signatures):
        raise HTTPException(status_code=415, detail=f"This file is not a valid {extension.lstrip('.').upper()} file.")
    return original, extension, content_type


def _store(content: bytes, extension: str, original: str, content_type: str) -> dict:
    storage = settings.document_storage_dir.resolve()
    storage.mkdir(parents=True, exist_ok=True)
    stored_name = f"{new_id().replace('-', '')}{extension}"
    try:
        (storage / stored_name).write_bytes(content)
    except OSError:
        raise HTTPException(status_code=500, detail="The file could not be saved. Please try again.")
    return {
        "stored_name": stored_name, "original_name": original, "content_type": content_type,
        "size": len(content), "sha256": hashlib.sha256(content).hexdigest(),
    }


def _read(file: dict) -> bytes:
    storage = settings.document_storage_dir.resolve()
    path = (storage / file["stored_name"]).resolve()
    if storage not in path.parents or not path.is_file():
        raise HTTPException(status_code=410, detail="The file for this document is missing from storage. Ask HR to upload it again.")
    return path.read_bytes()


# --- Shared helpers -------------------------------------------------------------------------------

def document_types(user: dict) -> list[DocumentType]:
    sensitive_ok = can_view_sensitive_documents(user)
    return [t for t in DOCUMENT_TYPES.values() if sensitive_ok or not t.sensitive]


def _type_or_422(code: str) -> DocumentType:
    doc_type = DOCUMENT_TYPES.get(code)
    if doc_type is None:
        raise HTTPException(status_code=422, detail="Unknown document type.")
    return doc_type


def _hidden_types(user: dict) -> list[str]:
    return [] if can_view_sensitive_documents(user) else [code for code, t in DOCUMENT_TYPES.items() if t.sensitive]


def _employee_or_404(db: Database, employee_id: str) -> dict:
    employee = db[EMPLOYEES].find_one({"_id": employee_id})
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found.")
    return employee


def _emails(db: Database, ids) -> dict[str, str]:
    ids = [i for i in set(ids) if i]
    return {u["_id"]: u["email"] for u in db[USERS].find({"_id": {"$in": ids}}, {"email": 1})} if ids else {}


def _people(db: Database, ids) -> dict[str, dict]:
    ids = list(set(ids))
    fields = {"employee_code": 1, "full_name": 1, "department_id": 1}
    return {e["_id"]: e for e in db[EMPLOYEES].find({"_id": {"$in": ids}}, fields)} if ids else {}


def _serialize(db: Database, docs: list[dict]) -> list[DocumentRead]:
    people = _people(db, [d["employee_id"] for d in docs])
    emails = _emails(db, [d.get("uploaded_by") for d in docs] + [d.get("reviewed_by") for d in docs])
    result = []
    for d in docs:
        person = people.get(d["employee_id"], {"_id": d["employee_id"], "employee_code": "—", "full_name": "Unknown employee"})
        result.append(DocumentRead(
            id=d["_id"], group_id=d["group_id"], version=d["version"],
            employee=PersonRef(id=person["_id"], employee_code=person["employee_code"], full_name=person["full_name"]),
            type=DOCUMENT_TYPES[d["type"]], title=d["title"], file=FileInfo(**{k: d["file"][k] for k in ("original_name", "content_type", "size")}),
            status=d["status"], issued_on=d.get("issued_on"), expires_on=d.get("expires_on"), replaces_id=d.get("replaces_id"),
            uploaded_by=emails.get(d.get("uploaded_by")), uploaded_by_employee=d.get("uploaded_by_employee", False),
            uploaded_at=d["uploaded_at"], review_note=d.get("review_note"), reviewed_by=emails.get(d.get("reviewed_by")),
            reviewed_at=d.get("reviewed_at"), archived_reason=d.get("archived_reason"),
        ))
    return result


def _check_dates(doc_type: DocumentType, issued_on: date | None, expires_on: date | None) -> None:
    today = today_ist()
    if issued_on and issued_on > today:
        raise HTTPException(status_code=422, detail="The issue date can't be in the future.")
    if expires_on and not doc_type.has_expiry:
        raise HTTPException(status_code=422, detail=f"{doc_type.name} documents don't have an expiry date.")
    if issued_on and expires_on and expires_on <= issued_on:
        raise HTTPException(status_code=422, detail="The expiry date must be after the issue date.")


def _supersede(db: Database, doc: dict) -> None:
    """The replaced version stops being current once its replacement is verified."""
    if doc.get("replaces_id"):
        db[EMPLOYEE_DOCUMENTS].update_one(
            {"_id": doc["replaces_id"], "status": {"$in": list(CURRENT)}},
            {"$set": {"status": "superseded", "superseded_by": doc["_id"], "superseded_at": _now()}},
        )


# --- Employee documents ---------------------------------------------------------------------------

def upload(
    db: Database, user: dict, *, employee_id: str, type_code: str, title: str | None, issued_on: date | None,
    expires_on: date | None, replaces_id: str | None, filename: str | None, content: bytes, by_employee: bool,
) -> DocumentRead:
    employee = _employee_or_404(db, employee_id)
    if employee.get("status") == "exited":
        raise HTTPException(status_code=409, detail="This employee has exited. Their documents are read-only.")
    doc_type = _type_or_422(type_code)
    if by_employee and not doc_type.employee_can_upload:
        raise HTTPException(status_code=403, detail=f"Only HR can upload {doc_type.name.lower()} documents.")
    if not by_employee and doc_type.sensitive and not can_view_sensitive_documents(user):
        raise HTTPException(status_code=403, detail="Only administrators can upload identity and bank documents.")
    _check_dates(doc_type, issued_on, expires_on)
    title = " ".join((title or "").split()) or doc_type.name
    if len(title) > 160:
        raise HTTPException(status_code=422, detail="The title can be at most 160 characters.")

    group_id, version = None, 1
    if replaces_id:
        replaced = db[EMPLOYEE_DOCUMENTS].find_one({"_id": replaces_id, "employee_id": employee_id})
        if replaced is None:
            raise HTTPException(status_code=404, detail="The document to replace was not found.")
        if replaced["type"] != type_code:
            raise HTTPException(status_code=422, detail="A new version must be the same type of document.")
        if replaced["status"] not in CURRENT:
            raise HTTPException(status_code=409, detail="That document has already been replaced or archived.")
        if db[EMPLOYEE_DOCUMENTS].find_one({"group_id": replaced["group_id"], "status": "pending", "_id": {"$ne": replaces_id}}, {"_id": 1}):
            raise HTTPException(status_code=409, detail="A new version of this document is already waiting for verification.")
        group_id = replaced["group_id"]
        latest = db[EMPLOYEE_DOCUMENTS].find_one({"group_id": group_id}, {"version": 1}, sort=[("version", -1)])
        version = latest["version"] + 1

    original, extension, content_type = validate_file(filename, content)
    now = _now()
    doc_id = new_id()
    doc = {
        "_id": doc_id, "group_id": group_id or doc_id, "version": version, "employee_id": employee_id, "type": type_code,
        "title": title, "file": _store(content, extension, original, content_type),
        "status": "pending" if by_employee else "verified",
        "issued_on": issued_on.isoformat() if issued_on else None, "expires_on": expires_on.isoformat() if expires_on else None,
        "replaces_id": replaces_id, "uploaded_by": user["_id"], "uploaded_by_employee": by_employee, "uploaded_at": now,
    }
    if not by_employee:
        doc.update(reviewed_by=user["_id"], reviewed_at=now)
    try:
        db[EMPLOYEE_DOCUMENTS].insert_one(doc)
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail="Someone uploaded a new version of this document at the same moment. Refresh and try again.")
    if doc["status"] == "verified":
        _supersede(db, doc)
    _audit(db, "document_uploaded", user, employee_id=employee_id, document_id=doc_id, type=type_code, by_employee=by_employee)
    _onboarding_changed(db, employee_id)
    return _serialize(db, [doc])[0]


def file_system_document(db: Database, *, employee_id: str, type_code: str, title: str, filename: str, content: bytes,
                         user_id: str | None, source: str) -> str:
    """File a document the system produced (the accepted offer letter at hire), verified, without the uploader role check.

    Only for files the app made itself: callers decide who may cause it (confirming a hire is HR's step).
    """
    _employee_or_404(db, employee_id)
    _type_or_422(type_code)
    original, extension, content_type = validate_file(filename, content)
    now, doc_id = _now(), new_id()
    doc = {
        "_id": doc_id, "group_id": doc_id, "version": 1, "employee_id": employee_id, "type": type_code, "title": title[:160],
        "file": _store(content, extension, original, content_type), "status": "verified", "issued_on": now.date().isoformat(),
        "expires_on": None, "replaces_id": None, "uploaded_by": user_id, "uploaded_by_employee": False, "uploaded_at": now,
        "reviewed_by": user_id, "reviewed_at": now, "source": source,
    }
    db[EMPLOYEE_DOCUMENTS].insert_one(doc)
    db[AUDIT_LOGS].insert_one({"event": "document_uploaded", "user_id": user_id, "employee_id": employee_id, "document_id": doc_id,
                               "type": type_code, "by_employee": False, "source": source, "created_at": now})
    return doc_id


def _onboarding_changed(db: Database, employee_id: str) -> None:
    from app.services import onboarding  # imported here: onboarding is optional for documents and must never block them

    onboarding.refresh_for_employee(db, employee_id)


def _query(
    user: dict, *, employee_id: str | None, status: str | None, type_code: str | None, expiring_within: int | None,
) -> dict:
    query: dict = {}
    hidden = _hidden_types(user)
    if type_code:
        if type_code in hidden:
            raise HTTPException(status_code=403, detail="Only administrators can see identity and bank documents.")
        query["type"] = type_code
    elif hidden:
        query["type"] = {"$nin": hidden}
    if employee_id:
        query["employee_id"] = employee_id
    if status == "current" or status is None:
        query["status"] = {"$in": list(CURRENT)}
    elif status != "all":
        query["status"] = status
    if expiring_within is not None:
        query["status"] = {"$in": ["pending", "verified"]}
        query["expires_on"] = {"$ne": None, "$lte": (today_ist() + timedelta(days=expiring_within)).isoformat()}
    return query


def list_documents(
    db: Database, user: dict, *, employee_id: str | None, status: str | None, type_code: str | None, q: str | None,
    expiring_within: int | None, page: int, page_size: int,
) -> DocumentPage:
    query = _query(user, employee_id=employee_id, status=status, type_code=type_code, expiring_within=expiring_within)
    if q and q.strip():
        pattern = {"$regex": re.escape(q.strip()), "$options": "i"}
        ids = [e["_id"] for e in db[EMPLOYEES].find({"$or": [{"full_name": pattern}, {"employee_code": pattern}]}, {"_id": 1}).limit(500)]
        query["$or"] = [{"title": pattern}, {"employee_id": {"$in": ids}}]
    if expiring_within is not None:
        sort = [("expires_on", 1)]
    elif status == "pending":
        sort = [("uploaded_at", 1)]  # oldest first: a queue
    else:
        sort = [("uploaded_at", -1)]
    total = db[EMPLOYEE_DOCUMENTS].count_documents(query)
    rows = list(db[EMPLOYEE_DOCUMENTS].find(query).sort(sort + [("_id", 1)]).skip((page - 1) * page_size).limit(page_size))
    return DocumentPage(items=_serialize(db, rows), total=total, page=page, page_size=page_size)


def summary(db: Database, user: dict) -> DocumentSummary:
    hidden = _hidden_types(user)
    base = {"type": {"$nin": hidden}} if hidden else {}
    today = today_ist()
    live = {**base, "status": {"$in": ["pending", "verified"]}}
    soon = (today + timedelta(days=EXPIRY_WINDOW_DAYS)).isoformat()
    return DocumentSummary(
        pending_verification=db[EMPLOYEE_DOCUMENTS].count_documents({**base, "status": "pending"}),
        expiring_soon=db[EMPLOYEE_DOCUMENTS].count_documents({**live, "expires_on": {"$ne": None, "$gte": today.isoformat(), "$lte": soon}}),
        expired=db[EMPLOYEE_DOCUMENTS].count_documents({**live, "expires_on": {"$ne": None, "$lt": today.isoformat()}}),
    )


def _doc_for_hr(db: Database, user: dict, document_id: str) -> dict:
    doc = db[EMPLOYEE_DOCUMENTS].find_one({"_id": document_id})
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    if doc["type"] in _hidden_types(user):
        raise HTTPException(status_code=403, detail="Only administrators can see identity and bank documents.")
    return doc


def get_document(db: Database, user: dict, document_id: str) -> DocumentRead:
    return _serialize(db, [_doc_for_hr(db, user, document_id)])[0]


def versions(db: Database, user: dict, document_id: str) -> list[DocumentRead]:
    doc = _doc_for_hr(db, user, document_id)
    rows = list(db[EMPLOYEE_DOCUMENTS].find({"group_id": doc["group_id"]}).sort("version", -1))
    return _serialize(db, rows)


def review(db: Database, user: dict, document_id: str, decision: str, note: str | None) -> DocumentRead:
    doc = _doc_for_hr(db, user, document_id)
    note = " ".join((note or "").split()) or None
    if decision == "reject" and not note:
        raise HTTPException(status_code=422, detail="Say why the document is rejected, so the employee can fix it.")
    updated = db[EMPLOYEE_DOCUMENTS].find_one_and_update(
        {"_id": document_id, "status": "pending"},
        {"$set": {"status": "verified" if decision == "verify" else "rejected", "review_note": note,
                  "reviewed_by": user["_id"], "reviewed_at": _now()}},
        return_document=ReturnDocument.AFTER,
    )
    if updated is None:
        raise HTTPException(status_code=409, detail="Only documents waiting for verification can be verified or rejected.")
    if decision == "verify":
        _supersede(db, updated)
    _audit(db, f"document_{'verified' if decision == 'verify' else 'rejected'}", user, employee_id=doc["employee_id"], document_id=document_id)
    _onboarding_changed(db, doc["employee_id"])
    return _serialize(db, [updated])[0]


def archive(db: Database, user: dict, document_id: str, reason: str) -> DocumentRead:
    doc = _doc_for_hr(db, user, document_id)
    updated = db[EMPLOYEE_DOCUMENTS].find_one_and_update(
        {"_id": document_id, "status": {"$in": list(CURRENT)}},
        {"$set": {"status": "archived", "archived_reason": " ".join(reason.split()), "archived_by": user["_id"], "archived_at": _now()}},
        return_document=ReturnDocument.AFTER,
    )
    if updated is None:
        raise HTTPException(status_code=409, detail="This document is already archived or replaced.")
    _audit(db, "document_archived", user, employee_id=doc["employee_id"], document_id=document_id)
    _onboarding_changed(db, doc["employee_id"])
    return _serialize(db, [updated])[0]


def download(db: Database, user: dict, document_id: str) -> tuple[dict, bytes]:
    doc = _doc_for_hr(db, user, document_id)
    content = _read(doc["file"])
    _audit(db, "document_downloaded", user, employee_id=doc["employee_id"], document_id=document_id, type=doc["type"])
    return doc["file"], content


# --- Self-service ---------------------------------------------------------------------------------

def my_documents(db: Database, user: dict, *, include_history: bool, page: int, page_size: int) -> DocumentPage:
    employee = own_employee_record(db, user)
    query: dict = {"employee_id": employee["_id"]}
    if not include_history:
        query["status"] = {"$in": list(CURRENT)}
    total = db[EMPLOYEE_DOCUMENTS].count_documents(query)
    rows = list(db[EMPLOYEE_DOCUMENTS].find(query).sort([("uploaded_at", -1), ("_id", 1)]).skip((page - 1) * page_size).limit(page_size))
    return DocumentPage(items=_serialize(db, rows), total=total, page=page, page_size=page_size)


def upload_own(db: Database, user: dict, **kwargs) -> DocumentRead:
    employee = own_employee_record(db, user)
    return upload(db, user, employee_id=employee["_id"], by_employee=True, **kwargs)


def _own_doc(db: Database, user: dict, document_id: str) -> dict:
    employee = own_employee_record(db, user)
    doc = db[EMPLOYEE_DOCUMENTS].find_one({"_id": document_id, "employee_id": employee["_id"]})
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    return doc


def my_download(db: Database, user: dict, document_id: str) -> tuple[dict, bytes]:
    doc = _own_doc(db, user, document_id)
    content = _read(doc["file"])
    _audit(db, "document_downloaded", user, employee_id=doc["employee_id"], document_id=document_id, type=doc["type"])
    return doc["file"], content


def withdraw_own(db: Database, user: dict, document_id: str) -> DocumentRead:
    doc = _own_doc(db, user, document_id)
    updated = db[EMPLOYEE_DOCUMENTS].find_one_and_update(
        {"_id": doc["_id"], "status": {"$in": ["pending", "rejected"]}, "uploaded_by_employee": True},
        {"$set": {"status": "archived", "archived_reason": "Withdrawn by the employee", "archived_by": user["_id"], "archived_at": _now()}},
        return_document=ReturnDocument.AFTER,
    )
    if updated is None:
        raise HTTPException(status_code=409, detail="Only your own uploads that are waiting or were rejected can be withdrawn. Ask HR to archive others.")
    _audit(db, "document_withdrawn", user, employee_id=doc["employee_id"], document_id=document_id)
    _onboarding_changed(db, doc["employee_id"])
    return _serialize(db, [updated])[0]


# --- Policies -------------------------------------------------------------------------------------

def _current_employee_ids(db: Database) -> list[str]:
    return [e["_id"] for e in db[EMPLOYEES].find({"status": {"$in": list(CURRENT_STATUSES)}}, {"_id": 1})]


def _policy_read(policy: dict, emails: dict[str, str], **extra) -> PolicyRead:
    return PolicyRead(
        id=policy["_id"], title=policy["title"], category=policy["category"], description=policy.get("description"),
        version_label=policy.get("version_label"), file=FileInfo(**{k: policy["file"][k] for k in ("original_name", "content_type", "size")}),
        requires_acknowledgement=policy["requires_acknowledgement"], status=policy["status"],
        published_by=emails.get(policy.get("published_by")), published_at=policy["published_at"], **extra,
    )


def publish_policy(
    db: Database, user: dict, *, title: str, category: str, description: str | None, version_label: str | None,
    requires_acknowledgement: bool, filename: str | None, content: bytes,
) -> PolicyRead:
    title = " ".join(title.split())
    if not 3 <= len(title) <= 160:
        raise HTTPException(status_code=422, detail="The title must be 3 to 160 characters.")
    original, extension, content_type = validate_file(filename, content)
    policy = {
        "_id": new_id(), "title": title, "category": category, "description": " ".join((description or "").split()) or None,
        "version_label": " ".join((version_label or "").split()) or None, "requires_acknowledgement": requires_acknowledgement,
        "file": _store(content, extension, original, content_type), "status": "active",
        "published_by": user["_id"], "published_at": _now(),
    }
    db[POLICIES].insert_one(policy)
    _audit(db, "policy_published", user, policy_id=policy["_id"])
    return _policy_read(policy, _emails(db, [user["_id"]]), acknowledged_count=0, audience_count=len(_current_employee_ids(db)))


def list_policies(db: Database, *, include_archived: bool, page: int, page_size: int) -> tuple[list[PolicyRead], int]:
    query = {} if include_archived else {"status": "active"}
    total = db[POLICIES].count_documents(query)
    policies = list(db[POLICIES].find(query).sort([("published_at", -1), ("_id", 1)]).skip((page - 1) * page_size).limit(page_size))
    current = _current_employee_ids(db)
    counts = {
        row["_id"]: row["count"] for row in db[POLICY_ACKNOWLEDGEMENTS].aggregate([
            {"$match": {"policy_id": {"$in": [p["_id"] for p in policies]}, "employee_id": {"$in": current}}},
            {"$group": {"_id": "$policy_id", "count": {"$sum": 1}}},
        ])
    }
    emails = _emails(db, [p.get("published_by") for p in policies])
    items = [_policy_read(p, emails, acknowledged_count=counts.get(p["_id"], 0), audience_count=len(current)) for p in policies]
    return items, total


def _policy_or_404(db: Database, policy_id: str, *, active_only: bool = False) -> dict:
    query = {"_id": policy_id, **({"status": "active"} if active_only else {})}
    policy = db[POLICIES].find_one(query)
    if policy is None:
        raise HTTPException(status_code=404, detail="Policy not found.")
    return policy


def policy_acknowledgements(db: Database, policy_id: str, *, acknowledged: bool, page: int, page_size: int) -> PolicyAcknowledgementPage:
    _policy_or_404(db, policy_id)
    acks = {a["employee_id"]: a["acknowledged_at"] for a in db[POLICY_ACKNOWLEDGEMENTS].find({"policy_id": policy_id})}
    query = {"status": {"$in": list(CURRENT_STATUSES)}, "_id": {"$in" if acknowledged else "$nin": list(acks)}}
    total = db[EMPLOYEES].count_documents(query)
    people = list(db[EMPLOYEES].find(query, {"employee_code": 1, "full_name": 1, "department_id": 1})
                  .sort([("full_name", 1), ("_id", 1)]).skip((page - 1) * page_size).limit(page_size))
    department_ids = [p.get("department_id") for p in people if p.get("department_id")]
    departments = {d["_id"]: d["name"] for d in db[DEPARTMENTS].find({"_id": {"$in": department_ids}}, {"name": 1})}
    items = [PolicyAcknowledgementRow(
        employee=PersonRef(id=p["_id"], employee_code=p["employee_code"], full_name=p["full_name"]),
        department_name=departments.get(p.get("department_id")), acknowledged_at=acks.get(p["_id"]),
    ) for p in people]
    return PolicyAcknowledgementPage(items=items, total=total, page=page, page_size=page_size)


def archive_policy(db: Database, user: dict, policy_id: str) -> None:
    _policy_or_404(db, policy_id)
    result = db[POLICIES].update_one({"_id": policy_id, "status": "active"}, {"$set": {"status": "archived", "archived_by": user["_id"], "archived_at": _now()}})
    if result.modified_count != 1:
        raise HTTPException(status_code=409, detail="This policy is already archived.")
    _audit(db, "policy_archived", user, policy_id=policy_id)


def policy_file(db: Database, user: dict, policy_id: str, *, employee_view: bool) -> tuple[dict, bytes]:
    policy = _policy_or_404(db, policy_id, active_only=employee_view)
    content = _read(policy["file"])
    _audit(db, "policy_downloaded", user, policy_id=policy_id)
    return policy["file"], content


def my_policies(db: Database, user: dict) -> list[PolicyRead]:
    employee = own_employee_record(db, user)
    policies = list(db[POLICIES].find({"status": "active"}).sort([("published_at", -1), ("_id", 1)]).limit(100))
    acks = {a["policy_id"]: a["acknowledged_at"] for a in db[POLICY_ACKNOWLEDGEMENTS].find(
        {"employee_id": employee["_id"], "policy_id": {"$in": [p["_id"] for p in policies]}})}
    emails = _emails(db, [p.get("published_by") for p in policies])
    return [_policy_read(p, emails, acknowledged_at=acks.get(p["_id"])) for p in policies]


def acknowledge(db: Database, user: dict, policy_id: str) -> PolicyRead:
    employee = own_employee_record(db, user)
    policy = _policy_or_404(db, policy_id, active_only=True)
    if not policy["requires_acknowledgement"]:
        raise HTTPException(status_code=409, detail="This document doesn't need to be acknowledged.")
    now = _now()
    now = now.replace(microsecond=now.microsecond // 1000 * 1000)  # MongoDB keeps milliseconds: answer the same twice
    try:
        db[POLICY_ACKNOWLEDGEMENTS].insert_one({"_id": new_id(), "policy_id": policy_id, "employee_id": employee["_id"], "acknowledged_at": now})
        _audit(db, "policy_acknowledged", user, policy_id=policy_id, employee_id=employee["_id"])
    except DuplicateKeyError:  # acknowledging twice is harmless: keep the first time
        now = db[POLICY_ACKNOWLEDGEMENTS].find_one({"policy_id": policy_id, "employee_id": employee["_id"]})["acknowledged_at"]
    return _policy_read(policy, _emails(db, [policy.get("published_by")]), acknowledged_at=now)
