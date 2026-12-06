"""Daily mood reminders (US-12, US-13; BR5: at most one notification a day; roadmap stage 7).

`reminder_loop` runs inside the API process (started in app.main when REMINDER_SCHEDULER_ENABLED) and calls
`send_due_reminders` every REMINDER_CHECK_SECONDS. A reminder is due when the user's local time is within
REMINDER_WINDOW_MINUTES after their chosen time, they have a registered device and no entry yet that day.

BR5 is kept by the database, not by timing: a `notification_logs` row (user, local day) is inserted
before sending, and its unique key lets only one run per day claim it. A failed send is not retried that
day. Nothing about the user's entries goes into the push.
"""
import asyncio
import logging
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import Date, cast, delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import push
from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models.mood_entry import MoodEntry, MoodStatus
from app.models.notification import DeviceToken, NotificationLog, NotificationSettings
from app.models.user import User

logger = logging.getLogger(__name__)

KIND_DAILY_REMINDER = "daily_reminder"
TITLE = "MoodFlow"
BODY = "Як минає твій день? Познач свій настрій."


def due_day(remind_at, tz_name: str, now: datetime) -> date | None:
    """The user's local day if `now` is within the window after their reminder time, else None."""
    try:
        tz = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        return None
    local_now = now.astimezone(tz)
    planned = datetime.combine(local_now.date(), remind_at, tzinfo=tz)
    if planned <= local_now < planned + timedelta(minutes=settings.REMINDER_WINDOW_MINUTES):
        return local_now.date()
    return None


async def _has_entry_on(db: AsyncSession, user_id, tz_name: str, day: date) -> bool:
    local_day = cast(func.timezone(tz_name, MoodEntry.logged_at), Date)
    found = await db.scalar(
        select(MoodEntry.id)
        .where(MoodEntry.user_id == user_id, MoodEntry.status == MoodStatus.CONFIRMED, local_day == day)
        .limit(1)
    )
    return found is not None


async def _claim_day(db: AsyncSession, user_id, day: date) -> bool:
    """Insert today's log row; False if a notification already went out (or is going out) today."""
    claimed = await db.scalar(
        insert(NotificationLog)
        .values(user_id=user_id, kind=KIND_DAILY_REMINDER, local_date=day, status="pending",
                created_at=datetime.now(UTC))
        .on_conflict_do_nothing(constraint="uq_notification_logs_user_id_local_date")
        .returning(NotificationLog.id)
    )
    await db.commit()
    return claimed is not None


async def _send_to_devices(db: AsyncSession, user_id) -> bool:
    devices = (await db.scalars(select(DeviceToken).where(DeviceToken.user_id == user_id))).all()
    delivered = False
    invalid = []
    for device in devices:
        result = await push.send_push(device.token, TITLE, BODY, {"type": KIND_DAILY_REMINDER})
        if result == push.PushResult.SENT:
            delivered = True
        elif result == push.PushResult.INVALID_TOKEN:
            invalid.append(device.id)
    if invalid:
        await db.execute(delete(DeviceToken).where(DeviceToken.id.in_(invalid)))
    return delivered


async def send_due_reminders(db: AsyncSession, now: datetime | None = None) -> int:
    """One scheduler pass. Returns how many users got a reminder."""
    if not push.is_enabled():
        return 0
    now = now or datetime.now(UTC)
    rows = await db.execute(
        select(NotificationSettings.user_id, NotificationSettings.remind_at, NotificationSettings.timezone)
        .join(User, User.id == NotificationSettings.user_id)
        .where(
            NotificationSettings.reminders_enabled.is_(True),
            User.is_active.is_(True),
            select(DeviceToken.id).where(DeviceToken.user_id == NotificationSettings.user_id).exists(),
        )
    )
    sent = 0
    for user_id, remind_at, tz_name in rows.all():
        day = due_day(remind_at, tz_name, now)
        if day is None:
            continue
        # The reminder is about making an entry; with one already made it would only be noise.
        if await _has_entry_on(db, user_id, tz_name, day):
            continue
        if not await _claim_day(db, user_id, day):
            continue
        delivered = await _send_to_devices(db, user_id)
        log = await db.scalar(
            select(NotificationLog).where(NotificationLog.user_id == user_id, NotificationLog.local_date == day)
        )
        if log is not None:
            log.status = "sent" if delivered else "failed"
        await db.commit()
        if delivered:
            sent += 1
        else:
            logger.warning("Reminder for user %s was not delivered", user_id)
    return sent


async def reminder_loop() -> None:
    """Runs until cancelled (app shutdown). A failed pass is logged and the loop goes on."""
    logger.info("Reminder scheduler started, every %s s", settings.REMINDER_CHECK_SECONDS)
    while True:
        try:
            async with AsyncSessionLocal() as db:
                count = await send_due_reminders(db)
            if count:
                logger.info("Sent %d reminder(s)", count)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Reminder pass failed")
        await asyncio.sleep(settings.REMINDER_CHECK_SECONDS)
