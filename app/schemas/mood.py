import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.schemas.auth import _empty_to_none
from app.schemas.tag import TagResponse

NOTE_MAX_LENGTH = 2000
MAX_TAGS_PER_ENTRY = 20


def _clean_note(v):
    v = _empty_to_none(v)
    return v.strip() if isinstance(v, str) else v


def _unique(ids: list[uuid.UUID]) -> list[uuid.UUID]:
    return list(dict.fromkeys(ids))


class MoodEntryCreateRequest(BaseModel):
    score: int = Field(ge=1, le=5)
    note: str | None = Field(default=None, max_length=NOTE_MAX_LENGTH)
    stress_level: int | None = Field(default=None, ge=1, le=5)
    sleep_hours: float | None = Field(default=None, ge=0, le=24)
    tag_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_TAGS_PER_ENTRY)

    @field_validator("note", mode="before")
    @classmethod
    def clean_note(cls, v):
        return _clean_note(v)

    @field_validator("tag_ids")
    @classmethod
    def unique_tags(cls, v):
        return _unique(v)


class MoodEntryUpdateRequest(BaseModel):
    """Only the fields sent are changed. `tag_ids` replaces the whole set of tags."""

    score: int | None = Field(default=None, ge=1, le=5)
    note: str | None = Field(default=None, max_length=NOTE_MAX_LENGTH)
    stress_level: int | None = Field(default=None, ge=1, le=5)
    sleep_hours: float | None = Field(default=None, ge=0, le=24)
    tag_ids: list[uuid.UUID] | None = Field(default=None, max_length=MAX_TAGS_PER_ENTRY)

    @field_validator("note", mode="before")
    @classmethod
    def clean_note(cls, v):
        return _clean_note(v)

    @field_validator("score")
    @classmethod
    def score_not_null(cls, v):
        if v is None:
            raise ValueError("score cannot be removed.")
        return v

    @field_validator("tag_ids")
    @classmethod
    def unique_tags(cls, v):
        if v is None:
            raise ValueError("tag_ids cannot be null, send an empty list to remove all tags.")
        return _unique(v)


class SupportContact(BaseModel):
    name: str
    phone: str
    hours: str


class MoodEntryResponse(BaseModel):
    id: uuid.UUID
    score: int
    note: str | None
    stress_level: int | None
    sleep_hours: float | None
    source: str
    status: str
    is_crisis_detected: bool
    logged_at: datetime
    created_at: datetime
    updated_at: datetime
    # After this moment PATCH returns 409 (BR7). Counted on the server, not on the phone.
    editable_until: datetime
    tags: list[TagResponse]
    # Filled only in the POST/PATCH response whose text triggered the crisis check (BR1).
    support_contacts: list[SupportContact] = []
