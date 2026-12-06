import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user
from app.core.database import get_db
from app.core.pagination import Pagination, pagination_params
from app.models.user import User
from app.schemas.analytics import (
    DEFAULT_TIMEZONE,
    CalendarResponse,
    ReportGenerateRequest,
    ReportResponse,
    TrendPeriod,
    TrendsResponse,
)
from app.schemas.common import Page
from app.services import analytics_service

router = APIRouter(prefix="/analytics", tags=["Analytics"])

TZ_QUERY = Query(DEFAULT_TIMEZONE, max_length=64, description="IANA time zone the days are counted in.")


@router.get(
    "/calendar",
    response_model=CalendarResponse,
    summary="Per-day averages of confirmed entries for one month (only days with entries)"
)
async def get_calendar(
    month: str = Query(..., description="YYYY-MM", examples=["2026-12"]),
    tz: str = TZ_QUERY,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await analytics_service.get_calendar(db, current_user, month, tz)


@router.get(
    "/trends",
    response_model=TrendsResponse,
    summary="Chart points and a summary: last 7 days, last 30 days, or last 12 months by month"
)
async def get_trends(
    period: TrendPeriod = Query("week"),
    tz: str = TZ_QUERY,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await analytics_service.get_trends(db, current_user, period, tz)


@router.post(
    "/generate",
    response_model=ReportResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a report for a period (needs at least 3 confirmed entries, else 422 insufficient_data)"
)
async def generate_report(
    payload: ReportGenerateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await analytics_service.generate_report(db, current_user, payload)


@router.get(
    "/reports",
    response_model=Page[ReportResponse],
    summary="The current user's reports, newest first"
)
async def list_reports(
    pagination: Pagination = Depends(pagination_params),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await analytics_service.list_reports(db, current_user, pagination)


@router.get(
    "/reports/{report_id}",
    response_model=ReportResponse,
    summary="Get one report"
)
async def get_report(
    report_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await analytics_service.get_report(db, current_user, report_id)


@router.delete(
    "/reports/{report_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a report"
)
async def delete_report(
    report_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    await analytics_service.delete_report(db, current_user, report_id)
