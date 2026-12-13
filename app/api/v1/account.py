"""The current user's profile picture and data: avatar (US-06/07), export (US-16), account deletion."""
from fastapi import APIRouter, Depends, File, Query, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user
from app.core import images
from app.core.config import settings
from app.core.database import get_db
from app.core.rate_limit import rate_limit
from app.models.user import User
from app.schemas.auth import AccountDeleteRequest, AvatarPresetRequest, AvatarPresetsResponse, UserResponse
from app.services import avatar_service, privacy_service

router = APIRouter(prefix="/auth", tags=["Account"])


@router.get(
    "/avatar-presets",
    response_model=AvatarPresetsResponse,
    summary="Avatar collection ids and the upload limits"
)
async def avatar_presets(current_user: User = Depends(get_current_user)):
    return AvatarPresetsResponse(
        presets=list(images.AVATAR_PRESETS),
        upload_formats=["jpeg", "png"],
        upload_max_bytes=settings.AVATAR_MAX_BYTES,
    )


@router.put(
    "/me/avatar",
    response_model=UserResponse,
    summary="Upload a profile photo (JPEG or PNG; metadata such as GPS is removed)"
)
async def upload_avatar(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await avatar_service.upload(db, current_user, file)


@router.put(
    "/me/avatar/preset",
    response_model=UserResponse,
    summary="Choose an avatar from the collection (replaces an uploaded photo)"
)
async def choose_avatar_preset(
    payload: AvatarPresetRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await avatar_service.set_preset(db, current_user, payload.preset)


@router.get(
    "/me/avatar",
    response_class=Response,
    responses={200: {"content": {"image/jpeg": {}, "image/png": {}}}},
    summary="The uploaded profile photo (404 avatar_not_found if none)"
)
async def get_avatar(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    content_type, data = await avatar_service.get_photo(db, current_user)
    return Response(content=data, media_type=content_type, headers={"Cache-Control": "private, max-age=3600"})


@router.delete(
    "/me/avatar",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove the profile picture"
)
async def delete_avatar(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    await avatar_service.remove(db, current_user)


@router.get(
    "/me/export",
    response_class=Response,
    dependencies=[Depends(rate_limit("export", limit=10, window_seconds=3600))],
    responses={200: {"content": {"application/json": {}, "text/csv": {}, privacy_service.XLSX_MEDIA_TYPE: {}}}},
    summary="Download my data: JSON with everything, CSV or XLSX with the mood entries (422 nothing_to_export)"
)
async def export_data(
    format: privacy_service.ExportFormat = Query("json"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    filename, media_type, content = await privacy_service.export_data(db, current_user, format)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


@router.post(
    "/me/delete-account",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(rate_limit("delete_account", limit=5, window_seconds=600))],
    summary="Delete the account and all its data for good (password required; DELETE /auth/me only deactivates)"
)
async def delete_account(
    payload: AccountDeleteRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    await privacy_service.delete_account(db, current_user, payload.password)
