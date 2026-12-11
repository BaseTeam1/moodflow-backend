"""Request/response models for the v1 contract (docs/companion-api.md)."""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class ReplyRequest(BaseModel):
    request_id: UUID
    locale: Literal["uk", "en"] = "uk"
    age_group: Literal["teen", "adult"]
    messages: list[Message] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def last_message_is_user(self) -> "ReplyRequest":
        if self.messages[-1].role != "user":
            raise ValueError("The last message must have role 'user'.")
        return self


class ReplyResponse(BaseModel):
    reply: str = Field(min_length=1, max_length=2000)
    crisis: bool
    model: str


# Stable codes for the backend's system tags; the backend maps them to its tag ids.
TagCode = Literal["study", "work", "sleep", "social", "rest", "activity"]


class MoodDraft(BaseModel):
    """A mood entry the model read out of the conversation. The user confirms or rejects it (BR3)."""

    score: int = Field(ge=1, le=5)
    stress_level: int | None = Field(default=None, ge=1, le=5)
    sleep_hours: float | None = Field(default=None, ge=0, le=24)
    tags: list[TagCode] = Field(default_factory=list, max_length=6)
    note: str | None = Field(default=None, min_length=1, max_length=500)


class ExtractResponse(BaseModel):
    # None: the conversation doesn't say enough about the user's mood.
    mood: MoodDraft | None
    crisis: bool
    model: str
