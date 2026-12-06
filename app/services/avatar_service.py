"""Profile picture: an uploaded photo (US-06) or one from the collection (US-07)."""
import logging
from datetime import UTC, datetime

from fastapi import UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import images
from app.core.config import settings
from app.core.crypto import decrypt_bytes, encrypt_bytes
from app.core.errors import AppError
from app.models.avatar import UserAvatar
from app.models.user import User

logger = logging.getLogger(__name__)


def _limits() -> dict:
    return {"formats": ["jpeg", "png"], "max_bytes": settings.AVATAR_MAX_BYTES}


async def upload(db: AsyncSession, user: User, file: UploadFile) -> User:
    # Read one byte past the limit instead of trusting the declared size.
    data = await file.read(settings.AVATAR_MAX_BYTES + 1)
    if len(data) > settings.AVATAR_MAX_BYTES:
        raise AppError(
            "The image is too large",
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            code="avatar_too_large",
            details=_limits(),
        )
    try:
        content_type, clean = images.clean_image(data)
    except images.InvalidImage:
        raise AppError(
            "Only JPEG and PNG images are supported",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="avatar_invalid_format",
            details=_limits(),
        ) from None

    now = datetime.now(UTC)
    avatar = await db.get(UserAvatar, user.id)
    if avatar is None:
        avatar = UserAvatar(user_id=user.id)
        db.add(avatar)
    avatar.content_type = content_type
    avatar.encrypted_data = encrypt_bytes(clean, user.id.bytes)
    avatar.updated_at = now
    user.avatar_preset = None
    user.avatar_updated_at = now
    await db.commit()
    await db.refresh(user)
    return user


async def set_preset(db: AsyncSession, user: User, preset: str) -> User:
    if preset not in images.AVATAR_PRESETS:
        raise AppError(
            "Unknown avatar",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="avatar_unknown_preset",
            details={"presets": list(images.AVATAR_PRESETS)},
        )
    avatar = await db.get(UserAvatar, user.id)
    if avatar is not None:
        await db.delete(avatar)
    user.avatar_preset = preset
    user.avatar_updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(user)
    return user


async def remove(db: AsyncSession, user: User) -> None:
    avatar = await db.get(UserAvatar, user.id)
    if avatar is not None:
        await db.delete(avatar)
    user.avatar_preset = None
    user.avatar_updated_at = None
    await db.commit()


async def get_photo(db: AsyncSession, user: User) -> tuple[str, bytes]:
    avatar = await db.get(UserAvatar, user.id)
    if avatar is None:
        raise AppError("No uploaded avatar", status_code=status.HTTP_404_NOT_FOUND, code="avatar_not_found")
    return avatar.content_type, decrypt_bytes(avatar.encrypted_data, user.id.bytes)

