"""Confirm a hire: an accepted offer becomes an employee record and an onboarding checklist (pipeline milestone 3).

Nothing is typed twice: name, email and phone come from the candidate; position, department, location, type, joining
date and pay from the accepted offer (the pay an administrator approved). HR may choose the department, manager and
checklist. Creating the employee is the step that must succeed; everything after it (filing the signed letter,
the checklist, the invitation) is best effort and reported as ``warnings`` so HR can finish it by hand.
"""

import logging
import re
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from pymongo.database import Database

from app.models import APPLICATIONS, AUDIT_LOGS, CANDIDATES, DEPARTMENTS, EMPLOYEE_HISTORY, EMPLOYEES, OFFERS, new_id
from app.schemas.employees import Compensation, EmployeeCreate
from app.schemas.onboarding import HireRequest
from app.schemas.payroll import PayrollProfile
from app.services import documents, employees, invites, offers, onboarding, pipeline_triggers

logger = logging.getLogger(__name__)

HIRE_CLAIM = timedelta(minutes=5)
TYPE_WORDS = {"full_time": ("full", "permanent"), "part_time": ("part",), "contract": ("contract", "consult", "freelance", "temporary"),
              "intern": ("intern", "trainee", "apprentice")}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def employment_type(text: str | None) -> str:
    """The directory's employment type from the job's free text ("Full-time", "Internship", "Contract (6 months)")."""
    words = (text or "").casefold()
    for kind in ("intern", "part_time", "contract", "full_time"):
        if any(word in words for word in TYPE_WORDS[kind]):
            return kind
    return "full_time"


def _department_id(db: Database, data: HireRequest, offer: dict) -> str | None:
    if data.department_id:
        return data.department_id  # create_employee checks it exists
    name = (offer.get("department") or "").strip()
    if not name:
        return None
    department = db[DEPARTMENTS].find_one({"name": {"$regex": f"^{re.escape(name)}$", "$options": "i"}}, {"_id": 1})
    return department["_id"] if department else None


def _claim(db: Database, offer_id: str) -> dict:
    offer = db[OFFERS].find_one({"_id": offer_id})
    if offer is None:
        raise HTTPException(status_code=404, detail="Offer not found.")
    if offer.get("employee_id"):
        raise HTTPException(status_code=409, detail="This hire is already confirmed.")
    if offer["status"] != "accepted":
        raise HTTPException(status_code=409, detail="Only an offer the candidate accepted can be turned into a hire.")
    claimed = db[OFFERS].find_one_and_update(
        {"_id": offer_id, "status": "accepted", "employee_id": None,
         "$or": [{"hiring_since": None}, {"hiring_since": {"$lt": _now() - HIRE_CLAIM}}]},
        {"$set": {"hiring_since": _now()}})
    if claimed is None:
        raise HTTPException(status_code=409, detail="Someone is confirming this hire right now. Reload in a moment.")
    return claimed


def _release(db: Database, offer_id: str) -> None:
    db[OFFERS].update_one({"_id": offer_id}, {"$set": {"hiring_since": None}})


def confirm_hire(db: Database, offer_id: str, data: HireRequest, user: dict) -> dict:
    offer = _claim(db, offer_id)
    try:
        application = db[APPLICATIONS].find_one({"_id": offer["application_id"]})
        if application is None:
            raise HTTPException(status_code=404, detail="Application not found.")
        if application.get("stage") == "rejected":
            raise HTTPException(status_code=409, detail="This application was rejected. Reopen it before confirming the hire.")
        candidate = db[CANDIDATES].find_one({"_id": offer["candidate_id"]}) or {}
        if not candidate.get("email"):
            raise HTTPException(status_code=422, detail="The candidate has no email address. Add one on the Candidate page first.")
        if db[EMPLOYEES].find_one({"email": candidate["email"].strip().lower()}, {"_id": 1}):
            raise HTTPException(status_code=409, detail="Someone in the directory already uses this candidate's email.")
        record = EmployeeCreate(
            full_name=candidate.get("name") or candidate["email"], email=candidate["email"], phone=candidate.get("phone"),
            department_id=_department_id(db, data, offer), manager_id=data.manager_id,
            designation=data.designation or offer.get("position_title"),
            employment_type=data.employment_type or employment_type(offer.get("employment_type")),
            work_location=data.work_location or offer.get("location"),
            date_of_joining=date.fromisoformat(offer["joining_date"]),
        )
        # Salary is set below from the approved offer, so whoever confirms (HR, not only admins) never types it.
        employee = employees.create_employee(db, record, user)
    except Exception:
        _release(db, offer_id)
        raise

    employee_id, now, warnings = employee.id, _now(), []
    if offer.get("annual_ctc"):
        compensation = Compensation(annual_ctc=float(offer["annual_ctc"])).model_dump()
        db[EMPLOYEES].update_one({"_id": employee_id}, {"$set": {
            "compensation": compensation,
            "payroll": PayrollProfile(pf_applicable=offer.get("pf_applicable", True)).model_dump(),
        }})
        db[EMPLOYEE_HISTORY].insert_one({
            "_id": new_id(), "employee_id": employee_id, "field": "compensation", "previous_value": None,
            "new_value": employees._history_value("compensation", compensation, db), "changed_by": user["_id"], "created_at": now,
        })
    db[EMPLOYEES].update_one({"_id": employee_id}, {"$set": {
        "application_id": application["_id"], "offer_id": offer["_id"], "candidate_id": offer["candidate_id"]}})
    db[OFFERS].update_one({"_id": offer["_id"]}, {
        "$set": {"employee_id": employee_id, "hired_at": now, "hired_by": user["_id"], "hiring_since": None, "updated_at": now},
        "$push": {"history": {"action": "hired", "by": user["_id"], "at": now, "version": offer["version"]}}})
    previous_stage = application.get("stage")
    db[APPLICATIONS].update_one({"_id": application["_id"]}, {"$set": {
        "stage": "hired", "employee_id": employee_id, "pipeline_status": "Hired", "pipeline_updated_at": now, "updated_at": now}})
    db[AUDIT_LOGS].insert_one({"event": "hire_confirmed", "application_id": application["_id"], "offer_id": offer["_id"],
                               "employee_id": employee_id, "previous_stage": previous_stage, "new_stage": "hired",
                               "user_id": user["_id"], "source": "hire", "fields": ["compensation"] if offer.get("annual_ctc") else [],
                               "created_at": now})
    pipeline_triggers.on_stage_changed(db, application["_id"], previous_stage, "hired", user["_id"])

    document_id = None
    try:
        content = offers._render(db, offers._get(db, offer["_id"]))
        document_id = documents.file_system_document(
            db, employee_id=employee_id, type_code="OFFER_LETTER", title=f"Offer letter {offer['code']} (accepted)",
            filename=f"offer-{offer['code']}-v{offer['version']}.pdf", content=content, user_id=user["_id"], source="offer")
    except Exception:  # noqa: BLE001 - the hire stands; HR can upload the letter
        logger.exception("Could not file the accepted offer letter for offer %s", offer["_id"])
        warnings.append("The signed offer letter couldn't be filed in documents. Download it from the offer and upload it.")

    onboarding_id = None
    try:
        onboarding_id = onboarding.start(db, employee_id, user, template_id=data.template_id,
                                         application_id=application["_id"], offer_id=offer["_id"])["_id"]
    except HTTPException as error:
        warnings.append(f"The onboarding checklist wasn't started: {error.detail}")
    except Exception:  # noqa: BLE001
        logger.exception("Could not start onboarding for employee %s", employee_id)
        warnings.append("The onboarding checklist wasn't started. Start it from the Onboarding page.")

    invite = None
    if data.invite:
        try:
            created = invites.create_employee_invite(db, employee_id, user)
            invite = {"signup_url": created.get("signup_url"), "email": created.get("email"), "emailed": created.get("emailed"),
                      "email_error": created.get("email_error")}
        except HTTPException as error:
            warnings.append(f"No self-service invitation was sent: {error.detail}")
        except Exception:  # noqa: BLE001
            logger.exception("Could not invite employee %s", employee_id)
            warnings.append("No self-service invitation was sent. Send it from the employee's page.")

    return {"employee_id": employee_id, "employee_code": employee.employee_code, "employee_name": employee.full_name,
            "onboarding_id": onboarding_id, "document_id": document_id, "invite": invite, "warnings": warnings}
