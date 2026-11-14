import logging
import uuid
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crisis import SUPPORT_CONTACTS, check_crisis
from app.core.crypto import decrypt, encrypt
from app.core.errors import AppError
from app.models.mood_comment import MoodEntryComment
from app.models.user import User
from app.schemas.comment import CommentRequest, CommentResponse
from app.services.mood_service import get_own_entry

logger = logging.getLogger(__name__)


def _to_response(comment: MoodEntryComment, user: User, *, crisis_triggered: bool = False) -> CommentResponse:
    return CommentResponse(
        id=comment.id,
        mood_entry_id=comment.mood_entry_id,
        text=decrypt(comment.encrypted_text, user.id.bytes),
        is_crisis_detected=comment.is_crisis_detected,
        created_at=comment.created_at,
        updated_at=comment.updated_at,
        support_contacts=SUPPORT_CONTACTS if crisis_triggered else [],
    )


def _set_text(comment: MoodEntryComment, user: User, text: str) -> bool:
    """Crisis check first (BR1), then encrypt (BR6). Returns True on a crisis match."""
    crisis = check_crisis(text)
    comment.encrypted_text = encrypt(text, user.id.bytes)
    comment.is_crisis_detected = crisis.detected
    return crisis.detected


def _log_crisis(comment: MoodEntryComment) -> None:
    # Only the id: the text and the matched phrases are the user's own words.
    logger.warning("Crisis check triggered for mood entry comment %s", comment.id)


async def _get_own_comment(db: AsyncSession, user: User, comment_id: uuid.UUID) -> MoodEntryComment:
    comment = await db.scalar(
        select(MoodEntryComment).where(MoodEntryComment.id == comment_id, MoodEntryComment.user_id == user.id)
    )
    if comment is None:
        raise AppError("Comment not found", status_code=status.HTTP_404_NOT_FOUND, code="comment_not_found")
    return comment


async def create_comment(
    db: AsyncSession,
    user: User,
    entry_id: uuid.UUID,
    payload: CommentRequest,
) -> CommentResponse:
    entry = await get_own_entry(db, user, entry_id)
    now = datetime.now(UTC)
    comment = MoodEntryComment(mood_entry_id=entry.id, user_id=user.id, created_at=now, updated_at=now)
    crisis_triggered = _set_text(comment, user, payload.text)
    db.add(comment)
    await db.commit()
    if crisis_triggered:
        _log_crisis(comment)
    return _to_response(comment, user, crisis_triggered=crisis_triggered)


async def list_comments(db: AsyncSession, user: User, entry_id: uuid.UUID) -> list[CommentResponse]:
    """Oldest first, so the comments read as a thread under the entry."""
    entry = await get_own_entry(db, user, entry_id)
    comments = await db.scalars(
        select(MoodEntryComment)
        .where(MoodEntryComment.mood_entry_id == entry.id)
        .order_by(MoodEntryComment.created_at, MoodEntryComment.id)
    )
    return [_to_response(comment, user) for comment in comments]


async def update_comment(
    db: AsyncSession,
    user: User,
    comment_id: uuid.UUID,
    payload: CommentRequest,
) -> CommentResponse:
    comment = await _get_own_comment(db, user, comment_id)
    crisis_triggered = _set_text(comment, user, payload.text)
    comment.updated_at = datetime.now(UTC)
    await db.commit()
    if crisis_triggered:
        _log_crisis(comment)
    return _to_response(comment, user, crisis_triggered=crisis_triggered)


async def delete_comment(db: AsyncSession, user: User, comment_id: uuid.UUID) -> None:
    comment = await _get_own_comment(db, user, comment_id)
    await db.delete(comment)
    await db.commit()
