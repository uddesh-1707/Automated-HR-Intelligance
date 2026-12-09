"""Employee self-service: signed-in employees see and update only their own record."""

from datetime import date

from fastapi import APIRouter, File, Form, Query, Response, UploadFile, status

from app.api.deps import EmployeeUser
from app.core.database import MongoDatabase
from app.schemas.attendance import EmployeeMonth, TodayAttendance
from app.schemas.employees import EmployeeRead, OwnProfileUpdate
from app.schemas.leave import (
    LeaveApply, LeaveBalance, LeaveCancel, LeaveDecision, LeaveDelegationCreate, LeaveDelegationPerson, LeaveDelegationRead, LeaveRequestPage, LeaveRequestRead, LeaveTypeRead, WorkingDaysQuote,
)
from app.services import attendance as attendance_service
from app.services import employees as service
from app.services import leave as leave_service
from app.services import payroll as payroll_service
from app.api.v1.payroll import pdf_response
from app.schemas.payroll import PayslipPage
from app.api.v1.documents import file_response, read_upload
from app.schemas.documents import DOCUMENT_TYPES, DocumentPage, DocumentRead, DocumentType, PolicyRead
from app.services import documents as documents_service

router = APIRouter()


@router.get("/profile", response_model=EmployeeRead)
def my_profile(db: MongoDatabase, user: EmployeeUser) -> EmployeeRead:
    return service.get_own_profile(db, user)


@router.patch("/profile", response_model=EmployeeRead)
def update_my_profile(data: OwnProfileUpdate, db: MongoDatabase, user: EmployeeUser) -> EmployeeRead:
    if "phone" not in data.model_fields_set:  # partial update: nothing sent, nothing changed
        return service.get_own_profile(db, user)
    return service.update_own_profile(db, user, data.phone)


@router.get("/attendance/today", response_model=TodayAttendance)
def my_attendance_today(db: MongoDatabase, user: EmployeeUser) -> TodayAttendance:
    return attendance_service.my_today(db, user)


@router.post("/attendance/check-in", response_model=TodayAttendance)
def check_in(db: MongoDatabase, user: EmployeeUser) -> TodayAttendance:
    return attendance_service.check_in(db, user)


@router.post("/attendance/check-out", response_model=TodayAttendance)
def check_out(db: MongoDatabase, user: EmployeeUser) -> TodayAttendance:
    return attendance_service.check_out(db, user)


@router.get("/attendance", response_model=EmployeeMonth)
def my_attendance_month(
    db: MongoDatabase, user: EmployeeUser, month: str | None = Query(default=None, pattern=r"^(19|20)\d{2}-(0[1-9]|1[0-2])$")
) -> EmployeeMonth:
    return attendance_service.my_month(db, user, month)


# --- Leave (own requests, plus decisions for managers on their direct reports) ---

def _this_year() -> int:
    return attendance_service.today_ist().year


@router.get("/leave/types", response_model=list[LeaveTypeRead])
def my_leave_types(db: MongoDatabase, user: EmployeeUser) -> list[LeaveTypeRead]:
    return leave_service.list_types(db)


@router.get("/leave/balances", response_model=list[LeaveBalance])
def my_leave_balances(db: MongoDatabase, user: EmployeeUser, year: int = Query(default_factory=_this_year, ge=2000, le=2100)) -> list[LeaveBalance]:
    return leave_service.my_balances(db, user, year)


@router.get("/leave/quote", response_model=WorkingDaysQuote)
def quote_leave_days(
    db: MongoDatabase, user: EmployeeUser, leave_type_id: str, start: date = Query(alias="from"), end: date = Query(alias="to"),
    half_day: str | None = Query(default=None, pattern="^(first_half|second_half)$"),
) -> WorkingDaysQuote:
    return leave_service.quote(db, user, leave_type_id, start, end, half_day)


@router.get("/leave/requests", response_model=LeaveRequestPage)
def my_leave_requests(
    db: MongoDatabase, user: EmployeeUser, year: int = Query(default_factory=_this_year, ge=2000, le=2100),
    page: int = Query(default=1, ge=1, le=10_000), page_size: int = Query(default=25, ge=1, le=100),
) -> LeaveRequestPage:
    return leave_service.my_requests(db, user, year, page, page_size)


@router.post("/leave/requests", response_model=LeaveRequestRead, status_code=201)
def apply_for_leave(data: LeaveApply, db: MongoDatabase, user: EmployeeUser) -> LeaveRequestRead:
    return leave_service.apply(db, user, data)


@router.post("/leave/requests/{request_id}/cancel", response_model=LeaveRequestRead)
def cancel_my_leave(request_id: str, data: LeaveCancel, db: MongoDatabase, user: EmployeeUser) -> LeaveRequestRead:
    return leave_service.cancel(db, request_id, data, user)


@router.get("/leave/team-requests", response_model=LeaveRequestPage)
def team_leave_requests(
    db: MongoDatabase, user: EmployeeUser,
    status_filter: str = Query(default="pending", alias="status", pattern="^(pending|approved|rejected|cancelled)$"),
    page: int = Query(default=1, ge=1, le=10_000), page_size: int = Query(default=25, ge=1, le=100),
) -> LeaveRequestPage:
    return leave_service.team_requests(db, user, status_filter, page, page_size)


@router.post("/leave/team-requests/{request_id}/decision", response_model=LeaveRequestRead)
def decide_team_leave(request_id: str, data: LeaveDecision, db: MongoDatabase, user: EmployeeUser) -> LeaveRequestRead:
    return leave_service.decide(db, request_id, data, user)


@router.get("/leave/delegates", response_model=list[LeaveDelegationPerson])
def leave_delegate_candidates(db: MongoDatabase, user: EmployeeUser) -> list[dict]:
    """Colleagues you can hand your leave approvals to."""
    return leave_service.delegate_candidates(db, user)


@router.get("/leave/delegations", response_model=list[LeaveDelegationRead])
def my_leave_delegations(db: MongoDatabase, user: EmployeeUser) -> list[dict]:
    """Delegations you gave (your approvals handled by a colleague) and received, still running or scheduled."""
    return leave_service.my_delegations(db, user)


@router.post("/leave/delegations", response_model=LeaveDelegationRead, status_code=201)
def delegate_my_approvals(data: LeaveDelegationCreate, db: MongoDatabase, user: EmployeeUser) -> dict:
    return leave_service.delegate_my_approvals(db, user, data)


@router.post("/leave/delegations/{delegation_id}/revoke", response_model=LeaveDelegationRead)
def revoke_my_delegation(delegation_id: str, db: MongoDatabase, user: EmployeeUser) -> dict:
    return leave_service.revoke_my_delegation(db, user, delegation_id)


# --- Payslips (finalized months only) ---

@router.get("/payslips", response_model=PayslipPage)
def my_payslips(db: MongoDatabase, user: EmployeeUser, page: int = Query(1, ge=1), page_size: int = Query(24, ge=1, le=100)) -> PayslipPage:
    return payroll_service.my_payslips(db, user, page, page_size)


@router.get("/payslips/{payslip_id}/pdf")
def my_payslip_pdf(payslip_id: str, db: MongoDatabase, user: EmployeeUser) -> Response:
    return pdf_response(payroll_service.my_payslip(db, user, payslip_id), payroll_service.get_settings(db))


# --- Documents and company policies ---

@router.get("/documents/types", response_model=list[DocumentType])
def my_document_types(user: EmployeeUser) -> list[DocumentType]:
    """Types an employee may upload themselves."""
    return [t for t in DOCUMENT_TYPES.values() if t.employee_can_upload]


@router.get("/documents", response_model=DocumentPage)
def my_documents(
    db: MongoDatabase, user: EmployeeUser, include_history: bool = False,
    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100),
) -> DocumentPage:
    return documents_service.my_documents(db, user, include_history=include_history, page=page, page_size=page_size)


@router.post("/documents", response_model=DocumentRead, status_code=status.HTTP_201_CREATED)
def upload_my_document(
    db: MongoDatabase, user: EmployeeUser,
    type: str = Form(max_length=20), title: str | None = Form(default=None, max_length=200),
    issued_on: date | None = Form(default=None), expires_on: date | None = Form(default=None),
    replaces_id: str | None = Form(default=None, max_length=64), file: UploadFile = File(...),
) -> DocumentRead:
    return documents_service.upload_own(db, user, type_code=type, title=title, issued_on=issued_on, expires_on=expires_on,
                                        replaces_id=replaces_id or None, filename=file.filename, content=read_upload(file))


@router.get("/documents/{document_id}/download")
def download_my_document(document_id: str, db: MongoDatabase, user: EmployeeUser) -> Response:
    return file_response(*documents_service.my_download(db, user, document_id))


@router.post("/documents/{document_id}/withdraw", response_model=DocumentRead)
def withdraw_my_document(document_id: str, db: MongoDatabase, user: EmployeeUser) -> DocumentRead:
    return documents_service.withdraw_own(db, user, document_id)


@router.get("/policies", response_model=list[PolicyRead])
def my_policies(db: MongoDatabase, user: EmployeeUser) -> list[PolicyRead]:
    return documents_service.my_policies(db, user)


@router.get("/policies/{policy_id}/download")
def download_policy(policy_id: str, db: MongoDatabase, user: EmployeeUser) -> Response:
    return file_response(*documents_service.policy_file(db, user, policy_id, employee_view=True))


@router.post("/policies/{policy_id}/acknowledge", response_model=PolicyRead)
def acknowledge_policy(policy_id: str, db: MongoDatabase, user: EmployeeUser) -> PolicyRead:
    return documents_service.acknowledge(db, user, policy_id)
