import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class QuotationFollowupResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    business_id: uuid.UUID
    service_request_id: uuid.UUID
    recipient_email: str
    subject: str
    html_body: str
    status: Literal["draft", "sending", "sent", "failed"]
    approved_by: uuid.UUID | None
    approved_at: datetime | None
    sent_at: datetime | None
    provider_message_id: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime
