"""Reminders (US-12, US-13; BR5: at most one notification a day) and device tokens. Stage 7."""
from datetime import UTC, datetime, time

import pytest

from app.core import push
from app.core.config import settings
from app.services import reminder_service
from tests.conftest import API, TestSession, auth_headers
from tests.test_moods import run_sql

NOTIFY = f"{API}/notifications"

# 10 November 2026, 18:05 UTC = 20:05 in Kyiv (UTC+2 in winter).
AT_20_05_KYIV = datetime(2026, 11, 10, 18, 5, tzinfo=UTC)


@pytest.fixture
async def headers(client):
    return await auth_headers(client)


class Pushes(list):
    """Recorded pushes; `results` sets what sending to a token returns (SENT by default)."""

    def __init__(self) -> None:
        super().__init__()
        self.results: dict[str, push.PushResult] = {}


@pytest.fixture
def pushes(monkeypatch) -> Pushes:
    """Turns pushes on and records them instead of sending."""
    sent = Pushes()

    async def fake_send(token, title, body, data=None):
        sent.append({"token": token, "title": title, "body": body, "data": data})
        return sent.results.get(token, push.PushResult.SENT)

    monkeypatch.setattr(settings, "PUSH_BACKEND", "fcm")
    monkeypatch.setattr(push, "send_push", fake_send)
    return sent


async def enable(client, headers, remind_at="20:00", tz="Europe/Kyiv", token="token-1"):
    resp = await client.put(
        f"{NOTIFY}/settings", json={"enabled": True, "remind_at": remind_at, "timezone": tz}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    resp = await client.post(f"{NOTIFY}/devices", json={"token": token, "platform": "android"}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def run(now: datetime) -> int:
    async with TestSession() as db:
        return await reminder_service.send_due_reminders(db, now)


# --- settings and devices -----------------------------------------------------------------------------


async def test_settings_default_off_at_20(client, headers):
    resp = await client.get(f"{NOTIFY}/settings", headers=headers)
    assert resp.status_code == 200
    assert resp.json() == {"enabled": False, "remind_at": "20:00:00", "timezone": "Europe/Kyiv"}


async def test_settings_saved(client, headers):
    resp = await client.put(
        f"{NOTIFY}/settings",
        json={"enabled": True, "remind_at": "08:30:45", "timezone": "Europe/Warsaw"},
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["remind_at"] == "08:30:00"
    resp = await client.get(f"{NOTIFY}/settings", headers=headers)
    assert resp.json() == {"enabled": True, "remind_at": "08:30:00", "timezone": "Europe/Warsaw"}


async def test_settings_unknown_timezone(client, headers):
    resp = await client.put(
        f"{NOTIFY}/settings", json={"enabled": True, "remind_at": "20:00", "timezone": "Mars/Base"}, headers=headers
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "invalid_timezone"


async def test_device_registration_is_idempotent_and_moves_between_accounts(client, headers):
    first = await enable(client, headers)
    again = await client.post(f"{NOTIFY}/devices", json={"token": "token-1", "platform": "android"}, headers=headers)
    assert again.status_code == 201
    assert again.json()["id"] == first["id"]

    other = await auth_headers(client, email="other@example.com")
    moved = await client.post(f"{NOTIFY}/devices", json={"token": "token-1", "platform": "android"}, headers=other)
    assert moved.json()["id"] == first["id"]
    # It is no longer the first account's device.
    resp = await client.delete(f"{NOTIFY}/devices/{first['id']}", headers=headers)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "device_not_found"
    resp = await client.delete(f"{NOTIFY}/devices/{first['id']}", headers=other)
    assert resp.status_code == 204


async def test_device_platform_is_checked(client, headers):
    resp = await client.post(f"{NOTIFY}/devices", json={"token": "t", "platform": "windows"}, headers=headers)
    assert resp.status_code == 422


# --- scheduler ----------------------------------------------------------------------------------------


async def test_reminder_sent_once_a_day(client, headers, pushes):
    await enable(client, headers)

    assert await run(AT_20_05_KYIV) == 1
    assert len(pushes) == 1
    assert pushes[0]["token"] == "token-1"
    assert pushes[0]["data"] == {"type": "daily_reminder"}

    # BR5: a later pass the same day, even after the time is changed, sends nothing.
    assert await run(AT_20_05_KYIV.replace(minute=30)) == 0
    await client.put(
        f"{NOTIFY}/settings", json={"enabled": True, "remind_at": "20:40", "timezone": "Europe/Kyiv"}, headers=headers
    )
    assert await run(AT_20_05_KYIV.replace(minute=45)) == 0
    assert len(pushes) == 1

    rows = (await run_sql("SELECT local_date, status FROM notification_logs")).all()
    assert [(str(r[0]), r[1]) for r in rows] == [("2026-11-10", "sent")]


async def test_reminder_only_inside_the_window(client, headers, pushes):
    await enable(client, headers)
    assert await run(AT_20_05_KYIV.replace(hour=17, minute=59)) == 0  # 19:59 in Kyiv
    window_end = AT_20_05_KYIV.replace(hour=18, minute=0).timestamp() + settings.REMINDER_WINDOW_MINUTES * 60
    assert await run(datetime.fromtimestamp(window_end, UTC)) == 0
    assert pushes == []


async def test_reminder_uses_the_users_time_zone(client, headers, pushes):
    # 20:00 in New York is 01:00 UTC the next day.
    await enable(client, headers, tz="America/New_York")
    assert await run(AT_20_05_KYIV) == 0
    assert await run(datetime(2026, 11, 11, 1, 5, tzinfo=UTC)) == 1


async def test_no_reminder_when_off_or_without_devices(client, headers, pushes):
    await client.put(
        f"{NOTIFY}/settings", json={"enabled": False, "remind_at": "20:00", "timezone": "Europe/Kyiv"}, headers=headers
    )
    await client.post(f"{NOTIFY}/devices", json={"token": "token-1", "platform": "ios"}, headers=headers)
    assert await run(AT_20_05_KYIV) == 0

    other = await auth_headers(client, email="other@example.com")
    await client.put(
        f"{NOTIFY}/settings", json={"enabled": True, "remind_at": "20:00", "timezone": "Europe/Kyiv"}, headers=other
    )
    assert await run(AT_20_05_KYIV) == 0
    assert pushes == []


async def test_no_reminder_after_an_entry_that_day(client, headers, pushes):
    await enable(client, headers)
    resp = await client.post(f"{API}/moods", json={"score": 4}, headers=headers)
    await run_sql(
        "UPDATE mood_entries SET logged_at = :at WHERE id = :id",
        at=datetime(2026, 11, 10, 9, 0, tzinfo=UTC),
        id=resp.json()["id"],
    )
    assert await run(AT_20_05_KYIV) == 0
    assert pushes == []


async def test_no_reminder_for_inactive_user(client, headers, pushes):
    await enable(client, headers)
    assert (await client.delete(f"{API}/auth/me", headers=headers)).status_code == 204
    assert await run(AT_20_05_KYIV) == 0


async def test_invalid_token_is_removed(client, headers, pushes):
    await enable(client, headers, token="dead-token")
    pushes.results["dead-token"] = push.PushResult.INVALID_TOKEN

    assert await run(AT_20_05_KYIV) == 0
    assert (await run_sql("SELECT count(*) FROM device_tokens")).scalar() == 0
    assert (await run_sql("SELECT status FROM notification_logs")).scalar() == "failed"


async def test_nothing_sent_when_push_is_disabled(client, headers, monkeypatch):
    monkeypatch.setattr(settings, "PUSH_BACKEND", "disabled")
    await enable(client, headers)
    assert await run(AT_20_05_KYIV) == 0
    assert (await run_sql("SELECT count(*) FROM notification_logs")).scalar() == 0


def test_due_day_window():
    assert reminder_service.due_day(time(20, 0), "Europe/Kyiv", AT_20_05_KYIV).isoformat() == "2026-11-10"
    assert reminder_service.due_day(time(20, 10), "Europe/Kyiv", AT_20_05_KYIV) is None
    assert reminder_service.due_day(time(20, 0), "Not/AZone", AT_20_05_KYIV) is None
