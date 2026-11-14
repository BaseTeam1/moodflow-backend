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
