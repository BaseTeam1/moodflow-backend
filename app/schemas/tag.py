import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.auth import _empty_to_none


def _strip(v):
    return v.strip() if isinstance(v, str) else v


class TagCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    category: str | None = Field(default=None, max_length=50)

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, v):
        return _strip(v)

    @field_validator("category", mode="before")
    @classmethod
    def blank_to_none(cls, v):
        return _strip(_empty_to_none(v))


class TagUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=50)
    category: str | None = Field(default=None, max_length=50)

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, v):
        return _strip(v)

    @field_validator("name")
    @classmethod
    def name_not_null(cls, v):
        if v is None:
            raise ValueError("name cannot be removed.")
        return v

    @field_validator("category", mode="before")
    @classmethod
    def blank_to_none(cls, v):
        return _strip(_empty_to_none(v))


class TagResponse(BaseModel):
    id: uuid.UUID
    name: str
    category: str | None
    is_system: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
