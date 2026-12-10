"""Job offers: HR drafts, an admin sets the pay and approves, HR sends, the candidate accepts or declines by link."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

OFFER_STATUSES = ("draft", "pending_approval", "approved", "sent", "accepted", "declined", "expired", "withdrawn")
PAY_FIELDS = ("annual_ctc", "pf_applicable")  # admin-only: salary is never shown to or written by anyone else


class OfferFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    position_title: str | None = Field(default=None, min_length=2, max_length=180)
    department: str | None = Field(default=None, max_length=120)
    location: str | None = Field(default=None, max_length=180)
    employment_type: str | None = Field(default=None, max_length=40)
    joining_date: date | None = None
    valid_days: int | None = Field(default=None, ge=1, le=60)  # how long the candidate has to answer, from sending
    notes: str | None = Field(default=None, max_length=3000)  # extra terms printed on the letter
    annual_ctc: int | None = Field(default=None, ge=1, le=1_000_000_000)
    pf_applicable: bool | None = None


class OfferCreate(OfferFields):
    application_id: str = Field(min_length=1, max_length=64)


class OfferUpdate(OfferFields):
    pass


class OfferNote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str | None = Field(default=None, max_length=1000)


class OfferReason(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=3, max_length=1000)


class OfferToken(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=128)


class OfferAnswer(OfferToken):
    decision: Literal["accept", "decline"]
    signed_name: str | None = Field(default=None, max_length=120)  # the candidate types their name to accept
    reason: str | None = Field(default=None, max_length=1000)
