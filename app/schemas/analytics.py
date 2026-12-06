import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

DEFAULT_TIMEZONE = "Europe/Kyiv"
TIMEZONE_FIELD = Field(
    default=DEFAULT_TIMEZONE,
    min_length=1,
    max_length=64,
    description="IANA time zone; days are counted in it (entries are stored in UTC).",
)

TrendPeriod = Literal["week", "month", "year"]


class DayStats(BaseModel):
    """Averages over the confirmed entries of one day (or one month for the yearly trend)."""

    date: date
    entries_count: int
    avg_score: float
    avg_stress_level: float | None
    avg_sleep_hours: float | None


class TagStats(BaseModel):
    tag_id: uuid.UUID
    name: str
    entries_count: int
    avg_score: float


class PeriodSummary(BaseModel):
    entries_count: int
    days_with_entries: int
    avg_score: float | None
    avg_stress_level: float | None
    avg_sleep_hours: float | None
    # Number of entries per mood score, keys "1".."5".
    score_distribution: dict[str, int]
    # Most used tags, at most 5.
    top_tags: list[TagStats]


class CalendarResponse(BaseModel):
    month: str = Field(description="YYYY-MM")
    timezone: str
    # Only days that have confirmed entries.
    days: list[DayStats]


class TrendsResponse(BaseModel):
    period: TrendPeriod
    timezone: str
    start: date
    end: date
    bucket: Literal["day", "month"]
    # Only buckets that have confirmed entries.
    points: list[DayStats]
    summary: PeriodSummary


class ReportGenerateRequest(BaseModel):
    period_start: date
    period_end: date
    timezone: str = TIMEZONE_FIELD

    @model_validator(mode="after")
    def check_period(self):
        if self.period_start > self.period_end:
            raise ValueError("period_start must not be after period_end.")
        return self


class ReportStats(BaseModel):
    summary: PeriodSummary
    days: list[DayStats]


class ReportResponse(BaseModel):
    id: uuid.UUID
    period_start: date
    period_end: date
    timezone: str
    entries_count: int
    summary: str
    stats: ReportStats
    generator: str
    created_at: datetime
