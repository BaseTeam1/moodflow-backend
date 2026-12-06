import uuid
from datetime import datetime, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.notification import DEFAULT_REMINDER_TIMEZONE


class ReminderSettings(BaseModel):
    enabled: bool
    remind_at: time = Field(description="Local time of day, HH:MM.", examples=["20:00"])
    timezone: str = Field(default=DEFAULT_REMINDER_TIMEZONE, min_length=1, max_length=64, description="IANA zone.")

    @field_validator("remind_at")
    @classmethod
    def whole_minutes(cls, v: time) -> time:
        # The scheduler works in minutes; seconds and a UTC offset would only confuse "20:00".
        return v.replace(second=0, microsecond=0, tzinfo=None)


class DeviceRegisterRequest(BaseModel):
    token: str = Field(min_length=1, max_length=4096, description="FCM registration token of this app install.")
    platform: Literal["android", "ios"]


class DeviceResponse(BaseModel):
    id: uuid.UUID
    platform: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
