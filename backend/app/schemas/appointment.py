import uuid
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AppointmentCreate(BaseModel):
    proposed_start_at: datetime
    duration_minutes: int = Field(default=60, ge=15, le=480)
    business_notes: str | None = Field(default=None, max_length=2000)

    @field_validator("proposed_start_at")
    @classmethod
    def validate_start_time(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Appointment time must include a timezone.")
        if value <= datetime.now(timezone.utc):
            raise ValueError("Appointment must be scheduled in the future.")
        return value


class AppointmentDecision(BaseModel):
    status: Literal["confirmed", "declined"]


class AppointmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    service_request_id: uuid.UUID
    proposed_start_at: datetime
    duration_minutes: int
    status: str
    business_notes: str | None
    proposed_by_user_id: uuid.UUID
    customer_responded_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AppointmentReschedule(AppointmentCreate):
    pass
