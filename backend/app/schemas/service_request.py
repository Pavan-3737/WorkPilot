import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


RequestStatus = Literal[
    "pending",
    "in_review",
    "quoted",
    "accepted",
    "declined",
    "completed",
    "cancelled",
]

BusinessRequestStatus = Literal[
    "pending",
    "in_review",
    "quoted",
    "declined",
    "completed",
    "cancelled",
]


class ServiceRequestCreate(BaseModel):
    customer_id: uuid.UUID | None = None
    service_id: uuid.UUID | None = None
    title: str = Field(min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    preferred_date: date | None = None

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 3:
            raise ValueError("Request title must contain at least 3 characters.")
        return value

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        return value or None


class ServiceRequestUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    preferred_date: date | None = None
    status: BusinessRequestStatus | None = None

    @model_validator(mode="after")
    def validate_update(self):
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided.")

        if "title" in self.model_fields_set and self.title is None:
            raise ValueError("Request title cannot be null.")

        if "status" in self.model_fields_set and self.status is None:
            raise ValueError("Request status cannot be null.")

        return self

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if len(value) < 3:
            raise ValueError("Request title must contain at least 3 characters.")
        return value

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        return value or None


class ServiceRequestResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    business_id: uuid.UUID
    customer_id: uuid.UUID | None
    service_id: uuid.UUID | None
    title: str
    description: str | None
    status: RequestStatus
    preferred_date: date | None
    created_at: datetime
    updated_at: datetime
