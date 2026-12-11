import enum
import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    LargeBinary,
    SmallInteger,
    String,
    Table,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.tag import Tag


class MoodSource(enum.StrEnum):
    MANUAL = "manual"
    AI = "ai"


class MoodStatus(enum.StrEnum):
    # BR3: AI entries stay drafts, outside history and statistics, until the user confirms them.
    DRAFT = "draft"
    CONFIRMED = "confirmed"


mood_entry_tags = Table(
    "mood_entry_tags",
    Base.metadata,
    Column("mood_entry_id", UUID(as_uuid=True), ForeignKey("mood_entries.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", UUID(as_uuid=True), ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True, index=True),
)


class MoodEntry(Base):
    __tablename__ = "mood_entries"
    __table_args__ = (
        CheckConstraint("score BETWEEN 1 AND 5", name="ck_mood_entries_score"),
        CheckConstraint("stress_level BETWEEN 1 AND 5", name="ck_mood_entries_stress_level"),
        CheckConstraint("sleep_hours BETWEEN 0 AND 24", name="ck_mood_entries_sleep_hours"),
        CheckConstraint("source IN ('manual', 'ai')", name="ck_mood_entries_source"),
        CheckConstraint("status IN ('draft', 'confirmed')", name="ck_mood_entries_status"),
        Index("ix_mood_entries_user_id_logged_at", "user_id", "logged_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    # app.core.crypto blob with the owner's id as AAD.
    encrypted_note: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    stress_level: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    sleep_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(10), default=MoodSource.MANUAL, nullable=False)
    status: Mapped[str] = mapped_column(String(10), default=MoodStatus.CONFIRMED, nullable=False)
    is_crisis_detected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # AI drafts (BR3): the conversation the draft was read from. Kept if the conversation is deleted.
    ai_conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ai_conversations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    logged_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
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

    # selectin: async sessions can't lazy-load, and every response includes the tags.
    tags: Mapped[list[Tag]] = relationship(secondary=mood_entry_tags, lazy="selectin", passive_deletes=True)
