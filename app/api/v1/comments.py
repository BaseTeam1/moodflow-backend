import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.comment import CommentRequest, CommentResponse
from app.services import comment_service

router = APIRouter(tags=["Comments"])


@router.post(
    "/moods/{entry_id}/comments",
    response_model=CommentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a comment to a mood entry (allowed at any age of the entry)"
)
async def create_comment(
    entry_id: uuid.UUID,
    payload: CommentRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await comment_service.create_comment(db, current_user, entry_id, payload)


@router.get(
    "/moods/{entry_id}/comments",
    response_model=list[CommentResponse],
    summary="List a mood entry's comments, oldest first"
)
async def list_comments(
    entry_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await comment_service.list_comments(db, current_user, entry_id)


@router.patch(
    "/comments/{comment_id}",
    response_model=CommentResponse,
    summary="Edit a comment"
)
async def update_comment(
    comment_id: uuid.UUID,
    payload: CommentRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await comment_service.update_comment(db, current_user, comment_id, payload)


@router.delete(
    "/comments/{comment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a comment"
)
async def delete_comment(
    comment_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    await comment_service.delete_comment(db, current_user, comment_id)
