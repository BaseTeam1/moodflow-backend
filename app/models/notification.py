import uuid
from datetime import UTC, date, datetime, time

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, String, Time, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

DEFAULT_REMIND_AT = time(20, 0)
DEFAULT_REMINDER_TIMEZONE = "Europe/Kyiv"


class NotificationSettings(Base):
    """Daily reminder settings (US-12 toggle, US-13 time). No row = reminders off, 20:00 Kyiv."""

    __tablename__ = "notification_settings"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    reminders_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Local time of day in `timezone`.
    remind_at: Mapped[time] = mapped_column(Time, default=DEFAULT_REMIND_AT, nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default=DEFAULT_REMINDER_TIMEZONE, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )


class DeviceToken(Base):
    """An FCM registration token of one app install. A token belongs to the account that registered it last."""

    __tablename__ = "device_tokens"
    __table_args__ = (CheckConstraint("platform IN ('android', 'ios')", name="ck_device_tokens_platform"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token: Mapped[str] = mapped_column(String(4096), nullable=False, unique=True)
    platform: Mapped[str] = mapped_column(String(10), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )


class NotificationLog(Base):
    """One row per notification day. BR5: at most one notification a day, enforced by the unique key, so two
    scheduler runs (or two workers) can't both send: the row is inserted before sending."""

    __tablename__ = "notification_logs"
    __table_args__ = (
        UniqueConstraint("user_id", "local_date", name="uq_notification_logs_user_id_local_date"),
        CheckConstraint("status IN ('pending', 'sent', 'failed')", name="ck_notification_logs_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # The user's calendar day in their reminder time zone.
    local_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
