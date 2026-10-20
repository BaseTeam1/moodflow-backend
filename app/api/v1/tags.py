import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.tag import TagCreateRequest, TagResponse, TagUpdateRequest
from app.services import tag_service

router = APIRouter(prefix="/tags", tags=["Tags"])


@router.get(
    "",
    response_model=list[TagResponse],
    summary="List system tags and the current user's own tags"
)
async def list_tags(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await tag_service.list_tags(db, current_user)


@router.post(
    "",
    response_model=TagResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a custom tag"
)
async def create_tag(
    payload: TagCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await tag_service.create_tag(db, current_user, payload)


@router.patch(
    "/{tag_id}",
    response_model=TagResponse,
    summary="Update a custom tag"
)
async def update_tag(
    tag_id: uuid.UUID,
    payload: TagUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await tag_service.update_tag(db, current_user, tag_id, payload)


@router.delete(
    "/{tag_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a custom tag"
)
async def delete_tag(
    tag_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    await tag_service.delete_tag(db, current_user, tag_id)
