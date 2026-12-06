import uuid
from datetime import UTC, date, datetime

from sqlalchemy import Boolean, Date, DateTime, Integer, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    first_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    birth_date: Mapped[date] = mapped_column(Date, nullable=False)
    parent_consent_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    parent_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Goes into the JWT as "ver"; bumping it (on password reset) revokes every token issued before.
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    # AI companion: explicit consent to send chat text to the model (NULL = not given or withdrawn).
    ai_consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Daily message counter (UTC day). Kept on the user, not counted from ai_messages, so deleting a chat
    # doesn't reset the limit.
    ai_usage_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    ai_usage_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    # Profile picture (US-06/US-07): a picture from the collection (app/core/images.AVATAR_PRESETS), or, when
    # NULL and avatar_updated_at is set, an uploaded photo in user_avatars.
    avatar_preset: Mapped[str | None] = mapped_column(String(32), nullable=True)
    avatar_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )
