import uuid
from datetime import date, datetime
from decimal import Decimal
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
    quoted_amount: Decimal | None = Field(
        default=None, ge=0, max_digits=10, decimal_places=2
    )
    quote_currency: str | None = Field(default="INR", min_length=3, max_length=3)
    quote_notes: str | None = Field(default=None, max_length=5000)

    @model_validator(mode="after")
    def validate_update(self):
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided.")

        if "title" in self.model_fields_set and self.title is None:
            raise ValueError("Request title cannot be null.")

        if "status" in self.model_fields_set and self.status is None:
            raise ValueError("Request status cannot be null.")

        quote_fields = {"quoted_amount", "quote_currency", "quote_notes"}
        if quote_fields.intersection(self.model_fields_set):
            if self.status != "quoted":
                raise ValueError(
                    "Quote details can only be supplied when issuing a quotation."
                )
            if self.quoted_amount is None:
                raise ValueError("A quotation amount is required.")

        return self

    @field_validator("quote_currency")
    @classmethod
    def clean_quote_currency(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip().upper()
        if len(value) != 3 or not value.isalpha():
            raise ValueError("Currency must be a three-letter code.")
        return value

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


class CustomerRequestDecision(BaseModel):
    status: Literal["accepted", "declined"]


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
    quoted_amount: Decimal | None
    quote_currency: str
    quote_notes: str | None
    created_at: datetime
    updated_at: datetime
