"""Reminder settings and device tokens (US-12, US-13; roadmap stage 7)."""
import uuid
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.notification import (
    DEFAULT_REMIND_AT,
    DEFAULT_REMINDER_TIMEZONE,
    DeviceToken,
    NotificationSettings,
)
from app.models.user import User
from app.schemas.notification import DeviceRegisterRequest, ReminderSettings
from app.services.analytics_service import resolve_timezone


async def get_settings(db: AsyncSession, user: User) -> ReminderSettings:
    row = await db.get(NotificationSettings, user.id)
    if row is None:
        return ReminderSettings(enabled=False, remind_at=DEFAULT_REMIND_AT, timezone=DEFAULT_REMINDER_TIMEZONE)
    return ReminderSettings(enabled=row.reminders_enabled, remind_at=row.remind_at, timezone=row.timezone)


async def update_settings(db: AsyncSession, user: User, payload: ReminderSettings) -> ReminderSettings:
    resolve_timezone(payload.timezone)
    row = await db.get(NotificationSettings, user.id)
    if row is None:
        row = NotificationSettings(user_id=user.id)
        db.add(row)
    row.reminders_enabled = payload.enabled
    row.remind_at = payload.remind_at
    row.timezone = payload.timezone
    row.updated_at = datetime.now(UTC)
    # Changing the time doesn't clear today's log entry, so it can't be used to get a second push (BR5).
    await db.commit()
    return payload


async def register_device(db: AsyncSession, user: User, payload: DeviceRegisterRequest) -> DeviceToken:
    """Idempotent. A token registered by another account moves to this one: one install, one signed-in user."""
    device = await db.scalar(select(DeviceToken).where(DeviceToken.token == payload.token))
    now = datetime.now(UTC)
    if device is None:
        device = DeviceToken(user_id=user.id, token=payload.token, platform=payload.platform, created_at=now)
        db.add(device)
    else:
        device.user_id = user.id
        device.platform = payload.platform
    device.last_seen_at = now
    await db.commit()
    return device


async def unregister_device(db: AsyncSession, user: User, device_id: uuid.UUID) -> None:
    device = await db.scalar(select(DeviceToken).where(DeviceToken.id == device_id, DeviceToken.user_id == user.id))
    if device is None:
        raise AppError("Device not found", status_code=status.HTTP_404_NOT_FOUND, code="device_not_found")
    await db.delete(device)
    await db.commit()
