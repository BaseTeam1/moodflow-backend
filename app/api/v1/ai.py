import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user
from app.core.database import get_db
from app.core.pagination import Pagination, pagination_params
from app.models.user import User
from app.schemas.ai import (
    AiDraftResponse,
    AiExchangeResponse,
    AiMessageRequest,
    AiMessageResponse,
    CompanionStatus,
    ConversationResponse,
)
from app.schemas.common import Page
from app.services import ai_service

router = APIRouter(prefix="/ai", tags=["AI Companion"])


@router.get("/status", response_model=CompanionStatus, summary="Age check, consent, daily limit, active chat")
async def get_status(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await ai_service.get_status(db, current_user)


@router.put(
    "/consent",
    response_model=CompanionStatus,
    summary="Give consent to send chat messages to the AI model (14+ only)",
)
async def give_consent(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await ai_service.give_consent(db, current_user)


@router.delete(
    "/consent",
    response_model=CompanionStatus,
    summary="Withdraw consent; stored chats stay readable and deletable",
)
async def withdraw_consent(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await ai_service.withdraw_consent(db, current_user)


@router.get(
    "/conversations/current",
    response_model=ConversationResponse,
    summary="The active conversation (404 conversation_not_found if there is none)",
)
async def get_current_conversation(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await ai_service.get_current_conversation(db, current_user)


@router.post(
    "/conversations",
    response_model=ConversationResponse,
    status_code=status.HTTP_201_CREATED,
    summary='"Нова розмова": end the active conversation and start a new one',
)
async def start_conversation(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await ai_service.start_conversation(db, current_user)


@router.delete(
    "/conversations",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete all of the user's conversations",
)
async def delete_all_conversations(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await ai_service.delete_all_conversations(db, current_user)


@router.delete(
    "/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a conversation with its messages",
)
async def delete_conversation(
    conversation_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await ai_service.delete_conversation(db, current_user, conversation_id)


@router.get(
    "/conversations/{conversation_id}/messages",
    response_model=Page[AiMessageResponse],
    summary="Messages of a conversation, newest first",
)
async def list_messages(
    conversation_id: uuid.UUID,
    pagination: Pagination = Depends(pagination_params),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await ai_service.list_messages(db, current_user, conversation_id, pagination)


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=AiExchangeResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Send a message to the companion and get its reply",
)
async def send_message(
    conversation_id: uuid.UUID,
    payload: AiMessageRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await ai_service.send_message(db, current_user, conversation_id, payload)


@router.post(
    "/conversations/{conversation_id}/draft",
    response_model=AiDraftResponse,
    summary="Make a draft mood entry from the conversation (BR3); confirm it with POST /moods/{id}/confirm",
)
async def create_draft(
    conversation_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await ai_service.create_draft(db, current_user, conversation_id)
