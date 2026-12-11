import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.mood import MoodEntryResponse, SupportContact

MESSAGE_MAX_LENGTH = 2000


class CompanionStatus(BaseModel):
    """What the app needs to decide which companion screen to show."""

    # False for users under 14: the companion is not available to them at all.
    age_allowed: bool
    consent_given_at: datetime | None
    # The model service is configured; it may still fail on a given call (503 companion_unavailable).
    service_configured: bool
    daily_limit: int
    messages_left_today: int
    active_conversation_id: uuid.UUID | None


class ConversationResponse(BaseModel):
    id: uuid.UUID
    created_at: datetime
    ended_at: datetime | None

    model_config = ConfigDict(from_attributes=True)


class AiMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=MESSAGE_MAX_LENGTH)

    @field_validator("content", mode="before")
    @classmethod
    def strip_content(cls, v):
        return v.strip() if isinstance(v, str) else v


class AiMessageResponse(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    role: Literal["user", "assistant"]
    content: str
    is_crisis_flag: bool
    created_at: datetime


class AiExchangeResponse(BaseModel):
    """Result of sending a message: the stored user message and the companion's reply."""

    user_message: AiMessageResponse
    reply: AiMessageResponse
    # Filled when the message or the reply was flagged (BR1). Show them next to the reply.
    support_contacts: list[SupportContact] = []
    messages_left_today: int


class AiDraftResponse(BaseModel):
    """`POST /ai/conversations/{id}/draft` (BR3). `draft` is None when the conversation doesn't say enough
    about today's mood, or when it suggests a crisis (then `support_contacts` is filled)."""

    draft: MoodEntryResponse | None
    support_contacts: list[SupportContact] = []
    messages_left_today: int
