import enum
import uuid
from datetime import UTC, datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, LargeBinary, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class AiRole(enum.StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


# `model` of assistant messages the backend wrote itself instead of asking the model.
MODEL_CRISIS = "backend:crisis"
MODEL_FILTERED = "backend:filtered"


class AiConversation(Base):
    """One chat with the companion. A user has at most one active (ended_at IS NULL) conversation;
    "Нова розмова" ends it and starts another. Kept until the user deletes it."""

    __tablename__ = "ai_conversations"
    __table_args__ = (
        Index(
            "uq_ai_conversations_one_active_per_user",
            "user_id",
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AiMessage(Base):
    """A chat message. Not editable. Content is encrypted with the owner's id as AAD (NFR-06)."""

    __tablename__ = "ai_messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="ck_ai_messages_role"),
        Index("ix_ai_messages_conversation_created", "conversation_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ai_conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    encrypted_content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # User message: matched the crisis keywords. Assistant message: the model flagged a crisis or its reply
    # matched the keywords. Flagged user messages and the backend's crisis replies are never sent to the model.
    is_crisis_flag: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Assistant messages: the service's model/prompt version, or MODEL_CRISIS / MODEL_FILTERED.
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
