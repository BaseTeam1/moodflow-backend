import uuid

from fastapi import APIRouter, Depends, Query, status
from pydantic import AwareDatetime, BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user
from app.core.database import get_db
from app.core.pagination import Pagination, pagination_params
from app.models.user import User
from app.schemas.common import Page
from app.schemas.mood import MoodEntryCreateRequest, MoodEntryResponse, MoodEntryUpdateRequest
from app.services import mood_service, privacy_service

router = APIRouter(prefix="/moods", tags=["Moods"])


@router.post(
    "",
    response_model=MoodEntryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a mood entry"
)
async def create_entry(
    payload: MoodEntryCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await mood_service.create_entry(db, current_user, payload)


@router.get(
    "",
    response_model=Page[MoodEntryResponse],
    summary="List the current user's confirmed mood entries, newest first"
)
async def list_entries(
    logged_from: AwareDatetime | None = Query(None, description="Inclusive, with a UTC offset."),
    logged_to: AwareDatetime | None = Query(None, description="Exclusive, with a UTC offset."),
    tag_id: list[uuid.UUID] | None = Query(None, description="Repeatable; entries with any of these tags."),
    pagination: Pagination = Depends(pagination_params),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await mood_service.list_entries(
        db,
        current_user,
        pagination,
        logged_from=logged_from,
        logged_to=logged_to,
        tag_ids=tag_id,
    )


@router.get(
    "/drafts",
    response_model=list[MoodEntryResponse],
    summary="AI drafts waiting for confirmation (BR3), newest first"
)
async def list_drafts(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await mood_service.list_drafts(db, current_user)


@router.get(
    "/{entry_id}",
    response_model=MoodEntryResponse,
    summary="Get one mood entry"
)
async def get_entry(
    entry_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await mood_service.get_entry(db, current_user, entry_id)


@router.patch(
    "/{entry_id}",
    response_model=MoodEntryResponse,
    summary="Update a mood entry within 24 hours of creation"
)
async def update_entry(
    entry_id: uuid.UUID,
    payload: MoodEntryUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await mood_service.update_entry(db, current_user, entry_id, payload)


@router.post(
    "/{entry_id}/confirm",
    response_model=MoodEntryResponse,
    summary="Confirm an AI draft (BR3), optionally with changes; delete it to reject"
)
async def confirm_entry(
    entry_id: uuid.UUID,
    payload: MoodEntryUpdateRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await mood_service.confirm_entry(db, current_user, entry_id, payload or MoodEntryUpdateRequest())


@router.delete(
    "/{entry_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a mood entry"
)
async def delete_entry(
    entry_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    await mood_service.delete_entry(db, current_user, entry_id)


class ClearHistoryResponse(BaseModel):
    deleted_entries: int
    deleted_reports: int


@router.delete(
    "",
    response_model=ClearHistoryResponse,
    summary="Clear the history: delete all my entries, their comments and my reports (US-17, cannot be undone)"
)
async def clear_history(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await privacy_service.clear_history(db, current_user)
