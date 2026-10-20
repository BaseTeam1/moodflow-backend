from dataclasses import dataclass

from fastapi import Query
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class Pagination:
    limit: int
    offset: int


def pagination_params(
    limit: int = Query(20, ge=1, le=100, description="Page size (1-100)."),
    offset: int = Query(0, ge=0, description="Number of items to skip."),
) -> Pagination:
    return Pagination(limit=limit, offset=offset)


async def paginate(db: AsyncSession, stmt: Select, pagination: Pagination) -> tuple[list, int]:
    """Run `stmt` for one page and return (items, total count of all matching rows)."""
    total = await db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    items = await db.scalars(stmt.limit(pagination.limit).offset(pagination.offset))
    return list(items), total or 0
