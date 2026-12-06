"""Analytics: calendar, trends and period reports (US: аналітика; BR2, BR3, BR4, BR6).

Only confirmed entries count (BR3: AI drafts stay out until confirmed). Crisis-flagged entries count
in the numbers like any other, but the report text never singles them out.

Entries are stored with a UTC `logged_at`; a day is a calendar day in the time zone the client sends.
Postgres converts the timestamps (`timezone(tz, logged_at)`), Python only validates the zone and
works out "today". The rows of one user for at most a year are few, so aggregation is done in Python.
"""
import logging
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import status
from sqlalchemy import Date, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt, encrypt
from app.core.errors import AppError
from app.core.pagination import Pagination, paginate
from app.models.analytical_report import AnalyticalReport
from app.models.mood_entry import MoodEntry, MoodStatus, mood_entry_tags
from app.models.tag import Tag
from app.models.user import User
from app.schemas.analytics import (
    CalendarResponse,
    DayStats,
    PeriodSummary,
    ReportGenerateRequest,
    ReportResponse,
    ReportStats,
    TagStats,
    TrendPeriod,
    TrendsResponse,
)
from app.schemas.common import Page
from app.services import report_text

logger = logging.getLogger(__name__)

MIN_REPORT_ENTRIES = 3  # BR4
MAX_REPORT_DAYS = 366
TOP_TAGS = 5


# --- time zones and periods ---------------------------------------------------------------------------

def resolve_timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise AppError(
            "Unknown time zone",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="invalid_timezone",
            details={"timezone": name},
        ) from None


def today_in(tz: ZoneInfo) -> date:
    return datetime.now(UTC).astimezone(tz).date()


def parse_month(value: str) -> tuple[date, date]:
    """'2026-12' -> (first day, last day)."""
    try:
        first = datetime.strptime(value, "%Y-%m").date()
    except ValueError:
        raise AppError(
            "month must look like YYYY-MM",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="invalid_month",
        ) from None
    next_month = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    return first, next_month - timedelta(days=1)


def trend_window(period: TrendPeriod, today: date) -> tuple[date, date]:
    """Week = the last 7 days, month = the last 30 days, year = the last 12 calendar months; all end today."""
    if period == "week":
        return today - timedelta(days=6), today
    if period == "month":
        return today - timedelta(days=29), today
    first = today.replace(day=1)
    for _ in range(11):
        first = (first - timedelta(days=1)).replace(day=1)
    return first, today


# --- loading entries ----------------------------------------------------------------------------------

@dataclass
class _Entry:
    id: uuid.UUID
    day: date
    score: int
    stress_level: int | None
    sleep_hours: float | None
    tags: list[tuple[uuid.UUID, str]] = field(default_factory=list)


async def _load_entries(db: AsyncSession, user: User, tz_name: str, start: date, end: date) -> list[_Entry]:
    """Confirmed entries whose local day is within [start, end], oldest first."""
    local_day = cast(func.timezone(tz_name, MoodEntry.logged_at), Date)
    rows = await db.execute(
        select(MoodEntry.id, local_day, MoodEntry.score, MoodEntry.stress_level, MoodEntry.sleep_hours)
        .where(
            MoodEntry.user_id == user.id,
            MoodEntry.status == MoodStatus.CONFIRMED,
            local_day >= start,
            local_day <= end,
        )
        .order_by(MoodEntry.logged_at, MoodEntry.id)
    )
    entries = [_Entry(id=r[0], day=r[1], score=r[2], stress_level=r[3], sleep_hours=r[4]) for r in rows]
    if entries:
        by_id = {e.id: e for e in entries}
        tag_rows = await db.execute(
            select(mood_entry_tags.c.mood_entry_id, Tag.id, Tag.name)
            .join(Tag, Tag.id == mood_entry_tags.c.tag_id)
            .where(mood_entry_tags.c.mood_entry_id.in_(by_id))
        )
        for entry_id, tag_id, name in tag_rows:
            by_id[entry_id].tags.append((tag_id, name))
    return entries


# --- aggregation --------------------------------------------------------------------------------------

def _avg(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None


def _bucket_stats(bucket: date, entries: list[_Entry]) -> DayStats:
    return DayStats(
        date=bucket,
        entries_count=len(entries),
        avg_score=_avg([e.score for e in entries]),
        avg_stress_level=_avg([e.stress_level for e in entries if e.stress_level is not None]),
        avg_sleep_hours=_avg([e.sleep_hours for e in entries if e.sleep_hours is not None]),
    )


def group_by_day(entries: list[_Entry], *, by_month: bool = False) -> list[DayStats]:
    buckets: dict[date, list[_Entry]] = defaultdict(list)
    for entry in entries:
        buckets[entry.day.replace(day=1) if by_month else entry.day].append(entry)
    return [_bucket_stats(day, buckets[day]) for day in sorted(buckets)]


def summarize(entries: list[_Entry]) -> PeriodSummary:
    distribution = Counter(e.score for e in entries)
    tag_scores: dict[uuid.UUID, list[int]] = defaultdict(list)
    tag_names: dict[uuid.UUID, str] = {}
    for entry in entries:
        for tag_id, name in entry.tags:
            tag_scores[tag_id].append(entry.score)
            tag_names[tag_id] = name
    top = sorted(tag_scores, key=lambda t: (-len(tag_scores[t]), tag_names[t].lower()))[:TOP_TAGS]
    return PeriodSummary(
        entries_count=len(entries),
        days_with_entries=len({e.day for e in entries}),
        avg_score=_avg([e.score for e in entries]),
        avg_stress_level=_avg([e.stress_level for e in entries if e.stress_level is not None]),
        avg_sleep_hours=_avg([e.sleep_hours for e in entries if e.sleep_hours is not None]),
        score_distribution={str(score): distribution.get(score, 0) for score in range(1, 6)},
        top_tags=[
            TagStats(
                tag_id=tag_id,
                name=tag_names[tag_id],
                entries_count=len(tag_scores[tag_id]),
                avg_score=_avg(tag_scores[tag_id]),
            )
            for tag_id in top
        ],
    )


# --- calendar and trends ------------------------------------------------------------------------------

async def get_calendar(db: AsyncSession, user: User, month: str, tz_name: str) -> CalendarResponse:
    resolve_timezone(tz_name)
    first, last = parse_month(month)
    entries = await _load_entries(db, user, tz_name, first, last)
    return CalendarResponse(month=first.strftime("%Y-%m"), timezone=tz_name, days=group_by_day(entries))


async def get_trends(db: AsyncSession, user: User, period: TrendPeriod, tz_name: str) -> TrendsResponse:
    tz = resolve_timezone(tz_name)
    start, end = trend_window(period, today_in(tz))
    entries = await _load_entries(db, user, tz_name, start, end)
    by_month = period == "year"
    return TrendsResponse(
        period=period,
        timezone=tz_name,
        start=start,
        end=end,
        bucket="month" if by_month else "day",
        points=group_by_day(entries, by_month=by_month),
        summary=summarize(entries),
    )


# --- reports ------------------------------------------------------------------------------------------

def _not_found() -> AppError:
    # Other users' reports are reported as missing so their existence isn't revealed.
    return AppError("Report not found", status_code=status.HTTP_404_NOT_FOUND, code="report_not_found")


def _to_response(report: AnalyticalReport, user: User) -> ReportResponse:
    return ReportResponse(
        id=report.id,
        period_start=report.period_start,
        period_end=report.period_end,
        timezone=report.timezone,
        entries_count=report.entries_count,
        summary=decrypt(report.encrypted_summary, user.id.bytes),
        stats=ReportStats.model_validate(report.stats),
        generator=report.generator,
        created_at=report.created_at,
    )


async def generate_report(db: AsyncSession, user: User, payload: ReportGenerateRequest) -> ReportResponse:
    tz = resolve_timezone(payload.timezone)
    if payload.period_end > today_in(tz):
        raise AppError(
            "The period cannot end in the future",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="period_in_future",
        )
    if (payload.period_end - payload.period_start).days + 1 > MAX_REPORT_DAYS:
        raise AppError(
            f"The period can be at most {MAX_REPORT_DAYS} days long",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="period_too_long",
        )

    entries = await _load_entries(db, user, payload.timezone, payload.period_start, payload.period_end)
    if len(entries) < MIN_REPORT_ENTRIES:
        raise AppError(
            f"A report needs at least {MIN_REPORT_ENTRIES} confirmed entries in the period",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="insufficient_data",
            details={"entries_count": len(entries), "required": MIN_REPORT_ENTRIES},
        )

    stats = ReportStats(summary=summarize(entries), days=group_by_day(entries))
    text = report_text.build(
        payload.period_start,
        payload.period_end,
        [(e.day, e.score, e.stress_level, e.sleep_hours) for e in entries],
        stats.summary,
    )
    report = AnalyticalReport(
        user_id=user.id,
        period_start=payload.period_start,
        period_end=payload.period_end,
        timezone=payload.timezone,
        entries_count=len(entries),
        stats=stats.model_dump(mode="json"),
        encrypted_summary=encrypt(text, user.id.bytes),
        generator=report_text.GENERATOR,
        created_at=datetime.now(UTC),
    )
    db.add(report)
    await db.commit()
    logger.info("Report %s generated from %d entries", report.id, len(entries))
    return _to_response(report, user)


async def list_reports(db: AsyncSession, user: User, pagination: Pagination) -> Page[ReportResponse]:
    stmt = (
        select(AnalyticalReport)
        .where(AnalyticalReport.user_id == user.id)
        .order_by(AnalyticalReport.created_at.desc(), AnalyticalReport.id.desc())
    )
    reports, total = await paginate(db, stmt, pagination)
    return Page(
        items=[_to_response(report, user) for report in reports],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


async def _get_own_report(db: AsyncSession, user: User, report_id: uuid.UUID) -> AnalyticalReport:
    report = await db.scalar(
        select(AnalyticalReport).where(AnalyticalReport.id == report_id, AnalyticalReport.user_id == user.id)
    )
    if report is None:
        raise _not_found()
    return report


async def get_report(db: AsyncSession, user: User, report_id: uuid.UUID) -> ReportResponse:
    return _to_response(await _get_own_report(db, user, report_id), user)


async def delete_report(db: AsyncSession, user: User, report_id: uuid.UUID) -> None:
    await db.delete(await _get_own_report(db, user, report_id))
    await db.commit()
