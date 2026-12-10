from fastapi import APIRouter

from app.api.v1.agent import router as agent_router
from app.api.v1.attendance import router as attendance_router
from app.api.v1.auth import router as auth_router
from app.api.v1.documents import policies_router
from app.api.v1.documents import router as documents_router
from app.api.v1.employees import router as employees_router
from app.api.v1.evaluations import router as evaluations_router
from app.api.v1.interviews import router as interviews_router
from app.api.v1.interview_workflow import router as interview_workflow_router
from app.api.v1.leave import router as leave_router
from app.api.v1.notifications import router as notifications_router
from app.api.v1.offers import public_router as offer_links_router
from app.api.v1.offers import router as offers_router
from app.api.v1.onboarding import me_router as my_onboarding_router
from app.api.v1.onboarding import router as onboarding_router
from app.api.v1.payroll import router as payroll_router
from app.api.v1.recruitment import router as recruitment_router
from app.api.v1.self_service import router as self_service_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth_router, prefix="/auth", tags=["auth"])
api_router.include_router(self_service_router, prefix="/me", tags=["employee self-service"])
api_router.include_router(notifications_router, prefix="/notifications", tags=["notifications"])
api_router.include_router(agent_router, prefix="/agent", tags=["hr assistant"])
api_router.include_router(attendance_router, prefix="/attendance", tags=["attendance"])
api_router.include_router(leave_router, prefix="/leave", tags=["leave"])
api_router.include_router(payroll_router, prefix="/payroll", tags=["payroll"])
api_router.include_router(documents_router, prefix="/documents", tags=["documents"])
api_router.include_router(policies_router, prefix="/policies", tags=["policies"])
api_router.include_router(employees_router, prefix="/employees", tags=["employees"])
api_router.include_router(recruitment_router, prefix="/recruitment", tags=["recruitment"])
api_router.include_router(evaluations_router, prefix="/evaluations", tags=["interviewer evaluation (token access)"])
api_router.include_router(interviews_router, prefix="/interviews", tags=["interviews"])
api_router.include_router(offers_router, prefix="/offers", tags=["offers"])
api_router.include_router(offer_links_router, prefix="/public/offers", tags=["offers (candidate link)"])
api_router.include_router(onboarding_router, prefix="/onboarding", tags=["onboarding"])
api_router.include_router(my_onboarding_router, prefix="/me/onboarding", tags=["employee self-service"])
api_router.include_router(interview_workflow_router, prefix="/interviews", tags=["interview workflow"])
