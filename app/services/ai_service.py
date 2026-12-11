"""AI Mood Companion (stage 6). The model itself lives in a separate service (app/core/companion_client.py).

Order of a user message: access (age, consent) → crisis keywords (on a match the model is NOT called,
the backend answers itself with support contacts; never blocked by the daily limit) → daily limit →
model → post-filter of the reply → crisis check of the reply. Never log message text, only ids.
"""
import logging
import uuid
from datetime import UTC, date, datetime, timedelta

from fastapi import status
from sqlalchemy import and_, case, delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import companion_client
from app.core.companion_client import ChatTurn, CompanionUnavailable
from app.core.companion_filter import CRISIS_REPLY, FALLBACK_REPLY, check_reply
from app.core.config import settings
from app.core.crisis import SUPPORT_CONTACTS, check_crisis
from app.core.crypto import decrypt, encrypt
from app.core.errors import AppError
from app.core.pagination import Pagination, paginate
from app.models.ai import MODEL_CRISIS, MODEL_FILTERED, AiConversation, AiMessage, AiRole
from app.models.tag import Tag
from app.models.user import User
from app.schemas.ai import (
    AiDraftResponse,
    AiExchangeResponse,
    AiMessageRequest,
    AiMessageResponse,
    CompanionStatus,
)
from app.schemas.common import Page
from app.services import mood_service

logger = logging.getLogger(__name__)

COMPANION_MIN_AGE = 14
ADULT_AGE = 18

# `/v1/extract` tag codes → the system tags seeded in migration a3f9c2d71e05.
DRAFT_TAG_IDS = {
    "study": uuid.UUID("99f6e40a-eb40-4a6f-b908-a369beafbf3c"),
    "work": uuid.UUID("865d725e-a489-41b4-84ea-ea3267bca644"),
    "sleep": uuid.UUID("9aa9eb30-ba0a-4189-83c9-02d393705751"),
    "social": uuid.UUID("cb3286e2-ed2f-4122-9882-6ad4f6fc124a"),
    "rest": uuid.UUID("e6aa7916-07be-4204-bae6-f2f52424197a"),
    "activity": uuid.UUID("0a1c8a40-bf19-4897-a828-d04b8d3adb4a"),
}


# --- access -------------------------------------------------------------------------------------------

def _age(birth_date: date, today: date | None = None) -> int:
    today = today or date.today()
    return today.year - birth_date.year - ((today.month, today.day) < (birth_date.month, birth_date.day))


def _age_allowed(user: User) -> bool:
    return _age(user.birth_date) >= COMPANION_MIN_AGE


def _ensure_age(user: User) -> None:
    if not _age_allowed(user):
        raise AppError(
            "The AI companion is available from the age of 14.",
            status_code=status.HTTP_403_FORBIDDEN,
            code="companion_age_restricted",
        )


def _ensure_access(user: User) -> None:
    _ensure_age(user)
    if user.ai_consent_at is None:
        raise AppError(
            "Consent to the AI companion is required.",
            status_code=status.HTTP_403_FORBIDDEN,
            code="companion_consent_required",
        )


def _ensure_service() -> None:
    if not companion_client.is_configured():
        raise _unavailable()


def _unavailable() -> AppError:
    return AppError(
        "The AI companion is temporarily unavailable.",
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        code="companion_unavailable",
    )


# --- daily limit (UTC day, counter on the user row) ---------------------------------------------------

def _today() -> date:
    return datetime.now(UTC).date()


async def _messages_left(db: AsyncSession, user: User) -> int:
    row = (await db.execute(select(User.ai_usage_date, User.ai_usage_count).where(User.id == user.id))).one()
    used = row.ai_usage_count if row.ai_usage_date == _today() else 0
    return max(settings.COMPANION_DAILY_LIMIT - used, 0)


async def _take_quota(db: AsyncSession, user: User) -> int | None:
    """Atomically count one message. Returns messages left today, or None if the limit is reached."""
    today = _today()
    used = await db.scalar(
        update(User)
        .where(
            User.id == user.id,
            or_(User.ai_usage_date.is_distinct_from(today), User.ai_usage_count < settings.COMPANION_DAILY_LIMIT),
        )
        .values(
            ai_usage_count=case((User.ai_usage_date == today, User.ai_usage_count + 1), else_=1),
            ai_usage_date=today,
        )
        .returning(User.ai_usage_count)
        .execution_options(synchronize_session=False)
    )
    return None if used is None else settings.COMPANION_DAILY_LIMIT - used


async def _refund_quota(db: AsyncSession, user: User) -> None:
    """The model didn't answer: the message wasn't stored, so it doesn't count."""
    await db.execute(
        update(User)
        .where(User.id == user.id, User.ai_usage_date == _today(), User.ai_usage_count > 0)
        .values(ai_usage_count=User.ai_usage_count - 1)
        .execution_options(synchronize_session=False)
    )


# --- status and consent -------------------------------------------------------------------------------

async def _active_conversation(db: AsyncSession, user: User) -> AiConversation | None:
    return await db.scalar(
        select(AiConversation).where(AiConversation.user_id == user.id, AiConversation.ended_at.is_(None))
    )


async def get_status(db: AsyncSession, user: User) -> CompanionStatus:
    active = await _active_conversation(db, user)
    return CompanionStatus(
        age_allowed=_age_allowed(user),
        consent_given_at=user.ai_consent_at,
        service_configured=companion_client.is_configured(),
        daily_limit=settings.COMPANION_DAILY_LIMIT,
        messages_left_today=await _messages_left(db, user),
        active_conversation_id=active.id if active else None,
    )


async def give_consent(db: AsyncSession, user: User) -> CompanionStatus:
    _ensure_age(user)
    if user.ai_consent_at is None:
        user.ai_consent_at = datetime.now(UTC)
        await db.commit()
    return await get_status(db, user)


async def withdraw_consent(db: AsyncSession, user: User) -> CompanionStatus:
    """Stops new messages to the model. Stored chats stay readable and deletable."""
    if user.ai_consent_at is not None:
        user.ai_consent_at = None
        await db.commit()
    return await get_status(db, user)


# --- conversations ------------------------------------------------------------------------------------

def _not_found() -> AppError:
    return AppError("Conversation not found", status_code=status.HTTP_404_NOT_FOUND, code="conversation_not_found")


async def _get_own_conversation(db: AsyncSession, user: User, conversation_id: uuid.UUID) -> AiConversation:
    conversation = await db.scalar(
        select(AiConversation).where(AiConversation.id == conversation_id, AiConversation.user_id == user.id)
    )
    if conversation is None:
        raise _not_found()
    return conversation


async def get_current_conversation(db: AsyncSession, user: User) -> AiConversation:
    conversation = await _active_conversation(db, user)
    if conversation is None:
        raise _not_found()
    return conversation


async def start_conversation(db: AsyncSession, user: User) -> AiConversation:
    """"Нова розмова": ends the active conversation (it is kept) and starts a new one."""
    _ensure_access(user)
    now = datetime.now(UTC)
    await db.execute(
        update(AiConversation)
        .where(AiConversation.user_id == user.id, AiConversation.ended_at.is_(None))
        .values(ended_at=now)
        .execution_options(synchronize_session=False)
    )
    conversation = AiConversation(user_id=user.id, created_at=now)
    db.add(conversation)
    try:
        await db.commit()
    except IntegrityError:
        # Another request started a conversation at the same moment (one active per user).
        await db.rollback()
        raise AppError(
            "Another conversation was started at the same time.",
            status_code=status.HTTP_409_CONFLICT,
            code="conversation_conflict",
        ) from None
    return conversation


async def delete_conversation(db: AsyncSession, user: User, conversation_id: uuid.UUID) -> None:
    conversation = await _get_own_conversation(db, user, conversation_id)
    await db.delete(conversation)
    await db.commit()


async def delete_all_conversations(db: AsyncSession, user: User) -> None:
    """Ended conversations aren't listed anywhere, so this is how the user removes them."""
    await db.execute(delete(AiConversation).where(AiConversation.user_id == user.id))
    await db.commit()


# --- messages -----------------------------------------------------------------------------------------

def _message_response(message: AiMessage, user: User) -> AiMessageResponse:
    return AiMessageResponse(
        id=message.id,
        conversation_id=message.conversation_id,
        role=message.role,
        content=decrypt(message.encrypted_content, user.id.bytes),
        is_crisis_flag=message.is_crisis_flag,
        created_at=message.created_at,
    )


def _new_message(
    conversation: AiConversation,
    user: User,
    role: AiRole,
    content: str,
    created_at: datetime,
    *,
    crisis: bool = False,
    model: str | None = None,
) -> AiMessage:
    return AiMessage(
        conversation_id=conversation.id,
        user_id=user.id,
        role=role,
        encrypted_content=encrypt(content, user.id.bytes),
        is_crisis_flag=crisis,
        model=model,
        created_at=created_at,
    )


async def list_messages(
    db: AsyncSession,
    user: User,
    conversation_id: uuid.UUID,
    pagination: Pagination,
) -> Page[AiMessageResponse]:
    """Newest first: the chat opens at the latest messages and loads older pages on scroll."""
    conversation = await _get_own_conversation(db, user, conversation_id)
    stmt = (
        select(AiMessage)
        .where(AiMessage.conversation_id == conversation.id)
        .order_by(AiMessage.created_at.desc())
    )
    items, total = await paginate(db, stmt, pagination)
    return Page(
        items=[_message_response(m, user) for m in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


def _age_group(user: User) -> str:
    return "adult" if _age(user.birth_date) >= ADULT_AGE else "teen"


async def _history_for_model(
    db: AsyncSession, user: User, conversation: AiConversation, limit: int | None = None
) -> list[ChatTurn]:
    """The latest messages before the new one, oldest first. Texts that matched the crisis keywords and the
    backend's own crisis replies are left out: the model never sees them (BR1)."""
    rows = await db.scalars(
        select(AiMessage)
        .where(
            AiMessage.conversation_id == conversation.id,
            ~and_(AiMessage.role == AiRole.USER, AiMessage.is_crisis_flag.is_(True)),
            AiMessage.model.is_distinct_from(MODEL_CRISIS),
        )
        .order_by(AiMessage.created_at.desc())
        .limit(limit or settings.COMPANION_HISTORY_LIMIT - 1)
    )
    turns = [ChatTurn(role=m.role, content=decrypt(m.encrypted_content, user.id.bytes)) for m in rows]
    return list(reversed(turns))


async def _save_exchange(db: AsyncSession, user_message: AiMessage, reply: AiMessage) -> None:
    db.add_all([user_message, reply])
    try:
        await db.commit()
    except IntegrityError:
        # The conversation was deleted while the model was answering.
        await db.rollback()
        raise _not_found() from None


async def send_message(
    db: AsyncSession,
    user: User,
    conversation_id: uuid.UUID,
    payload: AiMessageRequest,
) -> AiExchangeResponse:
    _ensure_access(user)
    conversation = await _get_own_conversation(db, user, conversation_id)
    if conversation.ended_at is not None:
        raise AppError(
            "This conversation has ended; start a new one.",
            status_code=status.HTTP_409_CONFLICT,
            code="conversation_ended",
        )
    text = payload.content
    received_at = datetime.now(UTC)

    if check_crisis(text).detected:
        # BR1: the model is not called; the backend answers with support contacts. Not limited, not counted.
        user_message = _new_message(conversation, user, AiRole.USER, text, received_at, crisis=True)
        reply = _new_message(
            conversation, user, AiRole.ASSISTANT, CRISIS_REPLY, received_at + timedelta(microseconds=1),
            crisis=True, model=MODEL_CRISIS,
        )
        await _save_exchange(db, user_message, reply)
        logger.warning("Crisis check triggered for AI message %s", user_message.id)
        return AiExchangeResponse(
            user_message=_message_response(user_message, user),
            reply=_message_response(reply, user),
            support_contacts=SUPPORT_CONTACTS,
            messages_left_today=await _messages_left(db, user),
        )

    _ensure_service()
    left = await _take_quota(db, user)
    if left is None:
        await db.rollback()
        raise AppError(
            f"Daily limit of {settings.COMPANION_DAILY_LIMIT} messages reached.",
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            code="companion_daily_limit",
        )
    history = await _history_for_model(db, user, conversation)
    # Commit before the (slow) model call so no transaction or connection is held while waiting.
    await db.commit()

    try:
        result = await companion_client.get_reply(
            [*history, ChatTurn(role="user", content=text)],
            age_group=_age_group(user),
        )
    except CompanionUnavailable:
        await _refund_quota(db, user)
        await db.commit()
        raise _unavailable() from None

    reply_text, model = result.reply, result.model
    if (reason := check_reply(reply_text)) is not None:
        reply_text, model = FALLBACK_REPLY, MODEL_FILTERED
    reply_crisis = result.crisis or check_crisis(reply_text).detected

    user_message = _new_message(conversation, user, AiRole.USER, text, received_at)
    reply = _new_message(
        conversation, user, AiRole.ASSISTANT, reply_text, max(datetime.now(UTC), received_at + timedelta(microseconds=1)),
        crisis=reply_crisis, model=model,
    )
    await _save_exchange(db, user_message, reply)
    if reason is not None:
        logger.warning("AI reply %s replaced by the post-filter (%s)", reply.id, reason)
    if reply_crisis:
        logger.warning("AI reply %s flagged as crisis", reply.id)
    return AiExchangeResponse(
        user_message=_message_response(user_message, user),
        reply=_message_response(reply, user),
        support_contacts=SUPPORT_CONTACTS if reply_crisis else [],
        messages_left_today=left,
    )


# --- AI drafts (BR3) ----------------------------------------------------------------------------------

async def create_draft(db: AsyncSession, user: User, conversation_id: uuid.UUID) -> AiDraftResponse:
    """"Зберегти як запис": the model reads today's mood out of the conversation and the backend stores it
    as a draft. Drafts stay out of history and statistics until the user confirms them. Counts as one
    message towards the daily limit."""
    _ensure_access(user)
    conversation = await _get_own_conversation(db, user, conversation_id)
    history = await _history_for_model(db, user, conversation, limit=settings.COMPANION_HISTORY_LIMIT)
    # The contract wants the last message from the user; the companion's last reply adds nothing here.
    while history and history[-1].role != "user":
        history.pop()
    if not history:
        raise AppError(
            "Tell the companion about your day first.",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="draft_nothing_to_read",
        )

    _ensure_service()
    left = await _take_quota(db, user)
    if left is None:
        await db.rollback()
        raise AppError(
            f"Daily limit of {settings.COMPANION_DAILY_LIMIT} messages reached.",
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            code="companion_daily_limit",
        )
    await db.commit()

    try:
        result = await companion_client.get_draft(history, age_group=_age_group(user))
    except CompanionUnavailable:
        await _refund_quota(db, user)
        await db.commit()
        raise _unavailable() from None

    mood = result.mood
    note = mood.note if mood else None
    if note is not None and (reason := check_reply(note)) is not None:
        # BR2: a note that trips the reply filter is dropped; the numbers are still useful.
        logger.warning("AI draft note for conversation %s dropped by the post-filter (%s)", conversation.id, reason)
        note = None
    if result.crisis or (note is not None and check_crisis(note).detected):
        # BR1: no draft, the app shows the support contacts.
        logger.warning("AI draft for conversation %s not created: crisis", conversation.id)
        return AiDraftResponse(draft=None, support_contacts=SUPPORT_CONTACTS, messages_left_today=left)
    if mood is None:
        return AiDraftResponse(draft=None, messages_left_today=left)

    tag_ids = [DRAFT_TAG_IDS[code] for code in dict.fromkeys(mood.tags)]
    tags = list(await db.scalars(select(Tag).where(Tag.id.in_(tag_ids), Tag.user_id.is_(None)))) if tag_ids else []
    entry = await mood_service.create_ai_draft(
        db,
        user,
        conversation_id=conversation.id,
        score=mood.score,
        stress_level=mood.stress_level,
        sleep_hours=mood.sleep_hours,
        tags=tags,
        note=note,
    )
    return AiDraftResponse(draft=mood_service.draft_response(entry, user), messages_left_today=left)
