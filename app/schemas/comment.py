import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.schemas.mood import NOTE_MAX_LENGTH, SupportContact


def _strip(v):
    return v.strip() if isinstance(v, str) else v


class CommentRequest(BaseModel):
    """Body of both create and update: the comment is only text."""

    text: str = Field(min_length=1, max_length=NOTE_MAX_LENGTH)

    @field_validator("text", mode="before")
    @classmethod
    def strip_text(cls, v):
        return _strip(v)


class CommentResponse(BaseModel):
    id: uuid.UUID
    mood_entry_id: uuid.UUID
    text: str
    is_crisis_detected: bool
    created_at: datetime
    updated_at: datetime
    # Filled only in the response whose text triggered the crisis check (BR1).
    support_contacts: list[SupportContact] = []
