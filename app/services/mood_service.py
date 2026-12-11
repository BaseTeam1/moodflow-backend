import logging
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crisis import SUPPORT_CONTACTS, check_crisis
from app.core.crypto import decrypt, encrypt
from app.core.errors import AppError
from app.core.pagination import Pagination, paginate
from app.models.mood_entry import MoodEntry, MoodSource, MoodStatus
from app.models.tag import Tag
from app.models.user import User
from app.schemas.common import Page
from app.schemas.mood import MoodEntryCreateRequest, MoodEntryResponse, MoodEntryUpdateRequest
from app.schemas.tag import TagResponse
from app.services import tag_service

logger = logging.getLogger(__name__)

EDIT_WINDOW = timedelta(hours=24)


def _editable_until(entry: MoodEntry) -> datetime:
    return entry.created_at + EDIT_WINDOW


def _to_response(entry: MoodEntry, user: User, *, crisis_triggered: bool = False) -> MoodEntryResponse:
    note = decrypt(entry.encrypted_note, user.id.bytes) if entry.encrypted_note is not None else None
    tags = sorted(entry.tags, key=lambda tag: tag.name.lower())
    return MoodEntryResponse(
        id=entry.id,
        score=entry.score,
        note=note,
        stress_level=entry.stress_level,
        sleep_hours=entry.sleep_hours,
        source=entry.source,
        status=entry.status,
        is_crisis_detected=entry.is_crisis_detected,
        logged_at=entry.logged_at,
        created_at=entry.created_at,
        updated_at=entry.updated_at,
        editable_until=_editable_until(entry),
        tags=[TagResponse.model_validate(tag) for tag in tags],
        support_contacts=SUPPORT_CONTACTS if crisis_triggered else [],
    )


def _draft_conflict() -> AppError:
    return AppError(
        "This is an AI draft: confirm or delete it first.",
        status_code=status.HTTP_409_CONFLICT,
        code="mood_entry_is_draft",
    )


def _set_note(entry: MoodEntry, user: User, note: str | None) -> bool:
    """Run the crisis check (BR1), then store the note encrypted (BR6). Returns True on a crisis match."""
    crisis = check_crisis(note)
    entry.encrypted_note = encrypt(note, user.id.bytes) if note else None
    entry.is_crisis_detected = crisis.detected
    return crisis.detected


def _log_crisis(entry: MoodEntry) -> None:
    # Only the id: the note and the matched phrases are the user's own words.
    logger.warning("Crisis check triggered for mood entry %s", entry.id)


async def get_own_entry(db: AsyncSession, user: User, entry_id: uuid.UUID) -> MoodEntry:
    entry = await db.scalar(select(MoodEntry).where(MoodEntry.id == entry_id, MoodEntry.user_id == user.id))
    # Other users' entries are reported as missing so their existence isn't revealed.
    if entry is None:
        raise AppError("Mood entry not found", status_code=status.HTTP_404_NOT_FOUND, code="mood_entry_not_found")
    return entry


async def create_entry(db: AsyncSession, user: User, payload: MoodEntryCreateRequest) -> MoodEntryResponse:
    now = datetime.now(UTC)
    entry = MoodEntry(
        user_id=user.id,
        score=payload.score,
        stress_level=payload.stress_level,
        sleep_hours=payload.sleep_hours,
        logged_at=now,
        created_at=now,
        updated_at=now,
        tags=await tag_service.get_visible_tags(db, user, payload.tag_ids),
    )
    crisis_triggered = _set_note(entry, user, payload.note)
    db.add(entry)
    await db.commit()
    if crisis_triggered:
        _log_crisis(entry)
    return _to_response(entry, user, crisis_triggered=crisis_triggered)


async def list_entries(
    db: AsyncSession,
    user: User,
    pagination: Pagination,
    *,
    logged_from: datetime | None = None,
    logged_to: datetime | None = None,
    tag_ids: list[uuid.UUID] | None = None,
) -> Page[MoodEntryResponse]:
    """Confirmed entries, newest first. `logged_to` is exclusive; several tags match any of them."""
    stmt = (
        select(MoodEntry)
        .where(MoodEntry.user_id == user.id, MoodEntry.status == MoodStatus.CONFIRMED)
        .order_by(MoodEntry.logged_at.desc(), MoodEntry.id.desc())
    )
    if logged_from is not None:
        stmt = stmt.where(MoodEntry.logged_at >= logged_from)
    if logged_to is not None:
        stmt = stmt.where(MoodEntry.logged_at < logged_to)
    if tag_ids:
        stmt = stmt.where(MoodEntry.tags.any(Tag.id.in_(tag_ids)))
    entries, total = await paginate(db, stmt, pagination)
    return Page(
        items=[_to_response(entry, user) for entry in entries],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


async def get_entry(db: AsyncSession, user: User, entry_id: uuid.UUID) -> MoodEntryResponse:
    return _to_response(await get_own_entry(db, user, entry_id), user)


async def update_entry(
    db: AsyncSession,
    user: User,
    entry_id: uuid.UUID,
    payload: MoodEntryUpdateRequest,
) -> MoodEntryResponse:
    entry = await get_own_entry(db, user, entry_id)
    if entry.status == MoodStatus.DRAFT:
        raise _draft_conflict()
    now = datetime.now(UTC)
    # BR7: older entries are only extended with comments.
    if now >= _editable_until(entry):
        raise AppError(
            "Mood entries can only be edited within 24 hours of creation",
            status_code=status.HTTP_409_CONFLICT,
            code="mood_entry_locked",
        )

    update_data = payload.model_dump(exclude_unset=True)
    if "tag_ids" in update_data:
        entry.tags = await tag_service.get_visible_tags(db, user, update_data.pop("tag_ids"))
    crisis_triggered = _set_note(entry, user, update_data.pop("note")) if "note" in update_data else False
    for field, value in update_data.items():
        setattr(entry, field, value)
    entry.updated_at = now
    await db.commit()
    if crisis_triggered:
        _log_crisis(entry)
    return _to_response(entry, user, crisis_triggered=crisis_triggered)


async def list_drafts(db: AsyncSession, user: User) -> list[MoodEntryResponse]:
    """AI drafts waiting for the user (BR3), newest first. They are not in the history or statistics."""
    entries = await db.scalars(
        select(MoodEntry)
        .where(MoodEntry.user_id == user.id, MoodEntry.status == MoodStatus.DRAFT)
        .order_by(MoodEntry.created_at.desc(), MoodEntry.id.desc())
    )
    return [_to_response(entry, user) for entry in entries]


async def create_ai_draft(
    db: AsyncSession,
    user: User,
    *,
    conversation_id: uuid.UUID,
    score: int,
    stress_level: int | None,
    sleep_hours: float | None,
    tags: list[Tag],
    note: str | None,
) -> MoodEntry:
    """A draft from the companion (BR3). Replaces the conversation's previous unconfirmed draft.
    The caller has already checked the note (crisis keywords, reply filter)."""
    await db.execute(
        delete(MoodEntry).where(
            MoodEntry.user_id == user.id,
            MoodEntry.ai_conversation_id == conversation_id,
            MoodEntry.status == MoodStatus.DRAFT,
        )
    )
    now = datetime.now(UTC)
    entry = MoodEntry(
        user_id=user.id,
        score=score,
        stress_level=stress_level,
        sleep_hours=sleep_hours,
        source=MoodSource.AI,
        status=MoodStatus.DRAFT,
        ai_conversation_id=conversation_id,
        logged_at=now,
        created_at=now,
        updated_at=now,
        tags=tags,
        encrypted_note=encrypt(note, user.id.bytes) if note else None,
    )
    db.add(entry)
    await db.commit()
    return entry


def draft_response(entry: MoodEntry, user: User) -> MoodEntryResponse:
    return _to_response(entry, user)


async def confirm_entry(
    db: AsyncSession,
    user: User,
    entry_id: uuid.UUID,
    payload: MoodEntryUpdateRequest,
) -> MoodEntryResponse:
    """BR3: the draft becomes a normal entry, with the user's changes if any. The 24-hour edit window
    (BR7) starts now; the entry keeps the moment the draft was made as `logged_at`."""
    entry = await get_own_entry(db, user, entry_id)
    if entry.status != MoodStatus.DRAFT:
        raise AppError(
            "Only AI drafts can be confirmed",
            status_code=status.HTTP_409_CONFLICT,
            code="mood_entry_not_draft",
        )
    update_data = payload.model_dump(exclude_unset=True)
    if "tag_ids" in update_data:
        entry.tags = await tag_service.get_visible_tags(db, user, update_data.pop("tag_ids"))
    crisis_triggered = _set_note(entry, user, update_data.pop("note")) if "note" in update_data else False
    for field, value in update_data.items():
        setattr(entry, field, value)
    now = datetime.now(UTC)
    entry.status = MoodStatus.CONFIRMED
    entry.created_at = now
    entry.updated_at = now
    await db.commit()
    if crisis_triggered:
        _log_crisis(entry)
    return _to_response(entry, user, crisis_triggered=crisis_triggered)


async def delete_entry(db: AsyncSession, user: User, entry_id: uuid.UUID) -> None:
    entry = await get_own_entry(db, user, entry_id)
    await db.delete(entry)
    await db.commit()
