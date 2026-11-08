import uuid
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.tag import Tag
from app.models.user import User
from app.schemas.tag import TagCreateRequest, TagUpdateRequest


def _visible_to(user: User):
    return or_(Tag.user_id.is_(None), Tag.user_id == user.id)


def _tag_not_found() -> AppError:
    return AppError("Tag not found", status_code=status.HTTP_404_NOT_FOUND, code="tag_not_found")


def _name_taken() -> AppError:
    return AppError("A tag with this name already exists", status_code=status.HTTP_409_CONFLICT, code="tag_name_taken")


async def _ensure_name_free(db: AsyncSession, user: User, name: str, exclude_id: uuid.UUID | None = None) -> None:
    # Case-insensitive and across system tags too, so a user can't shadow "Sleep" with "sleep".
    stmt = select(Tag.id).where(_visible_to(user), func.lower(Tag.name) == name.lower())
    if exclude_id is not None:
        stmt = stmt.where(Tag.id != exclude_id)
    if await db.scalar(stmt.limit(1)):
        raise _name_taken()


async def _commit_or_name_taken(db: AsyncSession) -> None:
    try:
        await db.commit()
    except IntegrityError:
        # A concurrent request created the same name first.
        await db.rollback()
        raise _name_taken() from None


async def _get_own_tag(db: AsyncSession, user: User, tag_id: uuid.UUID) -> Tag:
    tag = await db.scalar(select(Tag).where(Tag.id == tag_id, _visible_to(user)))
    # Other users' tags are reported as missing so their existence isn't revealed.
    if tag is None:
        raise _tag_not_found()
    if tag.is_system:
        raise AppError("System tags cannot be modified", status_code=status.HTTP_403_FORBIDDEN, code="system_tag_readonly")
    return tag


async def get_visible_tags(db: AsyncSession, user: User, tag_ids: list[uuid.UUID]) -> list[Tag]:
    """Load tags the user may attach to their data; any other id (`tag_ids` must be unique) gives 404."""
    if not tag_ids:
        return []
    tags = list(await db.scalars(select(Tag).where(Tag.id.in_(tag_ids), _visible_to(user))))
    if len(tags) != len(tag_ids):
        raise _tag_not_found()
    return tags


async def list_tags(db: AsyncSession, user: User) -> list[Tag]:
    """System tags first, then the user's own, each alphabetically."""
    stmt = select(Tag).where(_visible_to(user)).order_by(Tag.user_id.is_not(None), func.lower(Tag.name))
    return list(await db.scalars(stmt))


async def create_tag(db: AsyncSession, user: User, payload: TagCreateRequest) -> Tag:
    await _ensure_name_free(db, user, payload.name)
    tag = Tag(name=payload.name, category=payload.category, user_id=user.id)
    db.add(tag)
    await _commit_or_name_taken(db)
    await db.refresh(tag)
    return tag


async def update_tag(db: AsyncSession, user: User, tag_id: uuid.UUID, payload: TagUpdateRequest) -> Tag:
    tag = await _get_own_tag(db, user, tag_id)
    update_data = payload.model_dump(exclude_unset=True)
    if "name" in update_data:
        await _ensure_name_free(db, user, update_data["name"], exclude_id=tag.id)
    for field, value in update_data.items():
        setattr(tag, field, value)
    tag.updated_at = datetime.now(UTC)
    await _commit_or_name_taken(db)
    await db.refresh(tag)
    return tag


async def delete_tag(db: AsyncSession, user: User, tag_id: uuid.UUID) -> None:
    tag = await _get_own_tag(db, user, tag_id)
    await db.delete(tag)
    await db.commit()
