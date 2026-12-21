import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class TeamMemberCreate(BaseModel):
    email: EmailStr
    role: Literal["manager", "staff"]


class TeamMemberResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    role: Literal["owner", "manager", "staff"]
    joined_at: datetime
    full_name: str
    email: EmailStr

