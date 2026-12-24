from datetime import date
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class FetchRepairRequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_reference: str = Field(min_length=1, max_length=120)
    service_id: UUID | None = None
    title: str = Field(min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    preferred_date: date | None = None
    requester_email: str | None = Field(default=None, max_length=320)
