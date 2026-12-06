import uuid
from datetime import UTC, date, datetime

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, LargeBinary, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class AnalyticalReport(Base):
    """A report for a period: an immutable snapshot, never recalculated after the entries change.

    `stats` holds only numbers and tag names (the same data the tags table keeps in plain text).
    The written summary is encrypted with the owner's id as AAD, like notes (BR6).
    """

    __tablename__ = "analytical_reports"
    __table_args__ = (
        CheckConstraint("period_start <= period_end", name="ck_analytical_reports_period"),
        CheckConstraint("entries_count >= 3", name="ck_analytical_reports_entries_count"),
        Index("ix_analytical_reports_user_id_created_at", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    # Calendar days in `timezone`, both inclusive.
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    entries_count: Mapped[int] = mapped_column(Integer, nullable=False)
    stats: Mapped[dict] = mapped_column(JSONB, nullable=False)
    encrypted_summary: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # What wrote the summary, e.g. "template-v1" (later: the model/prompt version).
    generator: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
