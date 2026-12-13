"""The user's own data: export (US-16), clearing the history (US-17), deleting the account (roadmap stage 8).

Every table that holds user data references users.id with ON DELETE CASCADE, so deleting the user row
removes entries, comments, tags, reports, chats, codes, devices, the reminder log and the avatar.
Only ids are logged here, never the content.
"""
import csv
import io
import json
import logging
from collections import defaultdict
from datetime import UTC, datetime
from typing import Literal

from fastapi import status
from openpyxl import Workbook
from openpyxl.styles import Font
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt
from app.core.errors import AppError
from app.core.security import verify_password
from app.models.ai import AiConversation, AiMessage
from app.models.analytical_report import AnalyticalReport
from app.models.mood_comment import MoodEntryComment
from app.models.mood_entry import MoodEntry
from app.models.tag import Tag
from app.models.user import User
from app.services import notification_service

logger = logging.getLogger(__name__)

ExportFormat = Literal["json", "csv", "xlsx"]
EXPORT_VERSION = 1


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


async def _entries(db: AsyncSession, user: User) -> list[MoodEntry]:
    rows = await db.scalars(
        select(MoodEntry).where(MoodEntry.user_id == user.id).order_by(MoodEntry.logged_at, MoodEntry.id)
    )
    return list(rows.all())


def _note(entry: MoodEntry, user: User) -> str | None:
    if entry.encrypted_note is None:
        return None
    return decrypt(entry.encrypted_note, user.id.bytes)


def _tag_names(entry: MoodEntry) -> list[str]:
    names = [tag.name for tag in entry.tags]
    names.sort(key=str.lower)
    return names


async def _comments_by_entry(db: AsyncSession, user: User) -> dict:
    rows = await db.scalars(
        select(MoodEntryComment)
        .where(MoodEntryComment.user_id == user.id)
        .order_by(MoodEntryComment.created_at, MoodEntryComment.id)
    )
    grouped = defaultdict(list)
    for comment in rows.all():
        grouped[comment.mood_entry_id].append({
            "created_at": _iso(comment.created_at),
            "text": decrypt(comment.encrypted_text, user.id.bytes),
        })
    return grouped


async def _reports(db: AsyncSession, user: User) -> list[dict]:
    rows = await db.scalars(
        select(AnalyticalReport).where(AnalyticalReport.user_id == user.id).order_by(AnalyticalReport.created_at)
    )
    return [
        {
            "period_start": report.period_start.isoformat(),
            "period_end": report.period_end.isoformat(),
            "timezone": report.timezone,
            "entries_count": report.entries_count,
            "summary": decrypt(report.encrypted_summary, user.id.bytes),
            "stats": report.stats,
            "created_at": _iso(report.created_at),
        }
        for report in rows.all()
    ]


async def _conversations(db: AsyncSession, user: User) -> list[dict]:
    conversations = (await db.scalars(
        select(AiConversation).where(AiConversation.user_id == user.id).order_by(AiConversation.created_at)
    )).all()
    messages = (await db.scalars(
        select(AiMessage).where(AiMessage.user_id == user.id).order_by(AiMessage.created_at, AiMessage.id)
    )).all()
    grouped = defaultdict(list)
    for message in messages:
        grouped[message.conversation_id].append({
            "role": message.role,
            "content": decrypt(message.encrypted_content, user.id.bytes),
            "created_at": _iso(message.created_at),
        })
    return [
        {
            "created_at": _iso(conversation.created_at),
            "ended_at": _iso(conversation.ended_at),
            "messages": grouped[conversation.id],
        }
        for conversation in conversations
    ]


async def _json_export(db: AsyncSession, user: User, entries: list[MoodEntry]) -> bytes:
    comments = await _comments_by_entry(db, user)
    tags = (await db.scalars(select(Tag).where(Tag.user_id == user.id).order_by(Tag.name))).all()
    reminders = await notification_service.get_settings(db, user)
    data = {
        "format_version": EXPORT_VERSION,
        "exported_at": _iso(datetime.now(UTC)),
        "profile": {
            "email": user.email,
            "first_name": user.first_name,
            "birth_date": user.birth_date.isoformat(),
            "parent_email": user.parent_email,
            "created_at": _iso(user.created_at),
            "ai_consent_at": _iso(user.ai_consent_at),
        },
        "custom_tags": [{"name": tag.name, "category": tag.category} for tag in tags],
        "mood_entries": [
            {
                "logged_at": _iso(entry.logged_at),
                "score": entry.score,
                "stress_level": entry.stress_level,
                "sleep_hours": entry.sleep_hours,
                "note": _note(entry, user),
                "tags": _tag_names(entry),
                "source": entry.source,
                "status": entry.status,
                "comments": comments[entry.id],
            }
            for entry in entries
        ],
        "reports": await _reports(db, user),
        "companion_conversations": await _conversations(db, user),
        "reminders": reminders.model_dump(mode="json"),
    }
    return json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")


CSV_COLUMNS = ["logged_at", "score", "stress_level", "sleep_hours", "tags", "note"]
XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _csv_export(user: User, entries: list[MoodEntry]) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_COLUMNS)
    for entry in entries:
        writer.writerow([
            _iso(entry.logged_at),
            entry.score,
            "" if entry.stress_level is None else entry.stress_level,
            "" if entry.sleep_hours is None else entry.sleep_hours,
            "; ".join(_tag_names(entry)),
            _note(entry, user) or "",
        ])
    # BOM: Excel opens UTF-8 CSV with Cyrillic correctly only with it.
    return ("﻿" + out.getvalue()).encode("utf-8")


def _xlsx_export(user: User, entries: list[MoodEntry]) -> bytes:
    """The CSV columns as a real spreadsheet: no encoding guesswork, so Cyrillic survives in Google Sheets
    on Android, which reads CSV files as Latin-1. Times are in UTC (Excel has no time zones)."""
    book = Workbook()
    sheet = book.active
    sheet.title = "MoodFlow"
    sheet.append(["logged_at_utc", *CSV_COLUMNS[1:]])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for entry in entries:
        sheet.append([
            entry.logged_at.astimezone(UTC).replace(tzinfo=None),
            entry.score,
            entry.stress_level,
            entry.sleep_hours,
            "; ".join(_tag_names(entry)),
            _note(entry, user) or None,
        ])
    for row in sheet.iter_rows(min_row=2, max_col=1):
        row[0].number_format = "yyyy-mm-dd hh:mm"
    for column, width in zip("ABCDEF", (18, 8, 13, 12, 30, 60), strict=True):
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = "A2"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


async def export_data(db: AsyncSession, user: User, fmt: ExportFormat) -> tuple[str, str, bytes]:
    """(file name, media type, content). JSON holds everything; CSV and XLSX only the mood entries."""
    entries = await _entries(db, user)
    if not entries:
        raise AppError(
            "There are no entries to export",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="nothing_to_export",
        )
    day = datetime.now(UTC).date().isoformat()
    logger.info("User %s exported their data as %s", user.id, fmt)
    if fmt == "csv":
        return f"moodflow-{day}.csv", "text/csv; charset=utf-8", _csv_export(user, entries)
    if fmt == "xlsx":
        return f"moodflow-{day}.xlsx", XLSX_MEDIA_TYPE, _xlsx_export(user, entries)
    return f"moodflow-{day}.json", "application/json", await _json_export(db, user, entries)


async def clear_history(db: AsyncSession, user: User) -> dict[str, int]:
    """US-17: every entry (comments go with them) and the reports made from them. Tags and chats stay."""
    entries = await db.scalar(select(func.count()).select_from(MoodEntry).where(MoodEntry.user_id == user.id))
    reports = await db.scalar(
        select(func.count()).select_from(AnalyticalReport).where(AnalyticalReport.user_id == user.id)
    )
    await db.execute(delete(MoodEntry).where(MoodEntry.user_id == user.id))
    await db.execute(delete(AnalyticalReport).where(AnalyticalReport.user_id == user.id))
    await db.commit()
    logger.info("User %s cleared their history", user.id)
    return {"deleted_entries": entries or 0, "deleted_reports": reports or 0}


async def delete_account(db: AsyncSession, user: User, password: str) -> None:
    """Permanent. The password is checked again so an unlocked phone isn't enough."""
    if not verify_password(password, user.hashed_password):
        # 400, not 401: the mobile client logs out on 401.
        raise AppError("Incorrect password", code="invalid_password")
    user_id = user.id
    await db.execute(delete(User).where(User.id == user_id))
    await db.commit()
    logger.info("User %s deleted their account and data", user_id)
