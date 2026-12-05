"""Payroll API. Administrators only: payroll exposes salaries, PAN and bank details."""

from fastapi import APIRouter, Query, Response, status

from app.api.deps import AdminUser
from app.core.database import MongoDatabase
from app.schemas.payroll import (
    PayrollFinalize,
    PayrollProfile,
    PayrollRunCreate,
    PayrollRunDetail,
    PayrollRunPage,
    PayrollSettings,
    PayrollSettingsUpdate,
    PayslipRead,
    SalaryStructure,
)
from app.services import payroll as service
from app.services.payslip_pdf import render_payslip

router = APIRouter()


def pdf_response(slip: PayslipRead, settings: PayrollSettings) -> Response:
    filename = f"payslip-{slip.employee_code}-{slip.month}.pdf"
    return Response(
        content=render_payslip(slip, settings), media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


@router.get("/settings", response_model=PayrollSettings)
def get_settings(db: MongoDatabase, user: AdminUser) -> PayrollSettings:
    return service.get_settings(db)


@router.patch("/settings", response_model=PayrollSettings)
def update_settings(data: PayrollSettingsUpdate, db: MongoDatabase, user: AdminUser) -> PayrollSettings:
    return service.update_settings(db, data, user)


@router.get("/employees/{employee_id}/profile", response_model=PayrollProfile)
def get_profile(employee_id: str, db: MongoDatabase, user: AdminUser) -> PayrollProfile:
    return service.get_profile(db, employee_id)


@router.put("/employees/{employee_id}/profile", response_model=PayrollProfile)
def set_profile(employee_id: str, data: PayrollProfile, db: MongoDatabase, user: AdminUser) -> PayrollProfile:
    return service.set_profile(db, employee_id, data, user)


@router.get("/employees/{employee_id}/structure", response_model=SalaryStructure)
def structure_preview(employee_id: str, db: MongoDatabase, user: AdminUser) -> SalaryStructure:
    return service.structure_preview(db, employee_id)


@router.get("/runs", response_model=PayrollRunPage)
def list_runs(db: MongoDatabase, user: AdminUser, page: int = Query(1, ge=1), page_size: int = Query(24, ge=1, le=100)) -> PayrollRunPage:
    return service.list_runs(db, page, page_size)


@router.post("/runs", response_model=PayrollRunDetail, status_code=status.HTTP_201_CREATED)
def create_run(data: PayrollRunCreate, db: MongoDatabase, user: AdminUser) -> PayrollRunDetail:
    return service.create_run(db, data.month, user)


@router.get("/runs/{run_id}", response_model=PayrollRunDetail)
def get_run(run_id: str, db: MongoDatabase, user: AdminUser) -> PayrollRunDetail:
    return service.get_run(db, run_id)


@router.post("/runs/{run_id}/recalculate", response_model=PayrollRunDetail)
def recalculate(run_id: str, db: MongoDatabase, user: AdminUser) -> PayrollRunDetail:
    return service.recalculate(db, run_id, user)


@router.post("/runs/{run_id}/finalize", response_model=PayrollRunDetail)
def finalize(run_id: str, data: PayrollFinalize, db: MongoDatabase, user: AdminUser) -> PayrollRunDetail:
    return service.finalize(db, run_id, data.acknowledge_warnings, user)


@router.delete("/runs/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_run(run_id: str, db: MongoDatabase, user: AdminUser) -> None:
    service.delete_run(db, run_id, user)


@router.get("/runs/{run_id}/export")
def export_run(run_id: str, db: MongoDatabase, user: AdminUser) -> Response:
    run = service.get_run(db, run_id)
    return Response(
        content=service.export_csv(db, run_id, user), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="payroll-{run.month}.csv"', "Cache-Control": "no-store"},
    )


@router.get("/payslips/{payslip_id}/pdf")
def payslip_pdf(payslip_id: str, db: MongoDatabase, user: AdminUser) -> Response:
    return pdf_response(service.get_payslip(db, payslip_id), service.get_settings(db))
