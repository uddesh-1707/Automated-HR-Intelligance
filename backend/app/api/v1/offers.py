"""Job offers. HR routes use HRUser (pay fields are admin-only inside the service); approval and the letter with pay
are AdminUser; the candidate's routes take the one-time token in the body (POST), so it stays out of access logs."""

from fastapi import APIRouter, Response

from app.api.deps import AdminUser, HRUser
from app.core.database import MongoDatabase
from app.schemas.offers import OfferAnswer, OfferCreate, OfferNote, OfferReason, OfferToken, OfferUpdate
from app.schemas.onboarding import HireRequest
from app.services import hiring, offers

router = APIRouter()
public_router = APIRouter()


def _pdf(content: bytes, filename: str) -> Response:
    return Response(content=content, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


# --- The candidate's link (no sign-in) ----------------------------------------------------------------------------

@public_router.post("/view")
def view_offer_by_link(data: OfferToken, db: MongoDatabase) -> dict:
    return offers.public_view(db, data.token)


@public_router.post("/letter")
def offer_letter_by_link(data: OfferToken, db: MongoDatabase) -> Response:
    return _pdf(*offers.public_letter(db, data.token))


@public_router.post("/respond")
def respond_to_offer(data: OfferAnswer, db: MongoDatabase) -> dict:
    return offers.respond(db, data)


# --- HR and administrators ----------------------------------------------------------------------------------------

@router.post("", status_code=201)
def create_offer(data: OfferCreate, db: MongoDatabase, user: HRUser) -> dict:
    return offers.create(db, data, user)


@router.get("/application/{application_id}")
def offer_for_application(application_id: str, db: MongoDatabase, user: HRUser) -> dict:
    return {"offer": offers.for_application(db, application_id, user)}


@router.get("/{offer_id}")
def get_offer(offer_id: str, db: MongoDatabase, user: HRUser) -> dict:
    return offers.get(db, offer_id, user)


@router.patch("/{offer_id}")
def update_offer(offer_id: str, data: OfferUpdate, db: MongoDatabase, user: HRUser) -> dict:
    return offers.update(db, offer_id, data, user)


@router.post("/{offer_id}/submit")
def submit_offer(offer_id: str, db: MongoDatabase, user: HRUser) -> dict:
    return offers.submit(db, offer_id, user)


@router.post("/{offer_id}/approve")
def approve_offer(offer_id: str, db: MongoDatabase, user: AdminUser) -> dict:
    return offers.approve(db, offer_id, user)


@router.post("/{offer_id}/send-back")
def send_offer_back(offer_id: str, data: OfferReason, db: MongoDatabase, user: AdminUser) -> dict:
    return offers.send_back(db, offer_id, data.reason, user)


@router.post("/{offer_id}/send")
def send_offer(offer_id: str, db: MongoDatabase, user: HRUser) -> dict:
    return offers.send(db, offer_id, user)


@router.post("/{offer_id}/revise")
def revise_offer(offer_id: str, data: OfferNote, db: MongoDatabase, user: HRUser) -> dict:
    return offers.revise(db, offer_id, data.note, user)


@router.post("/{offer_id}/withdraw")
def withdraw_offer(offer_id: str, data: OfferReason, db: MongoDatabase, user: HRUser) -> dict:
    return offers.withdraw(db, offer_id, data.reason, user)


@router.get("/{offer_id}/letter")
def offer_letter(offer_id: str, db: MongoDatabase, user: AdminUser) -> Response:
    return _pdf(*offers.letter(db, offer_id, user))


@router.post("/{offer_id}/hire", status_code=201)
def confirm_hire(offer_id: str, data: HireRequest, db: MongoDatabase, user: HRUser) -> dict:
    """The accepted offer becomes an employee record, a filed letter, an onboarding checklist and an invitation."""
    return hiring.confirm_hire(db, offer_id, data, user)
