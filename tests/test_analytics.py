"""Analytics: calendar, trends, reports. BR2 (no diagnosis), BR3 (drafts excluded), BR4 (>= 3 entries), BR6."""
import re
from datetime import UTC, date, datetime, timedelta

import pytest

from app.core.companion_filter import check_reply
from app.core.crypto import decrypt
from app.services import analytics_service, report_text
from tests.conftest import API, auth_headers
from tests.test_moods import custom_tag, run_sql

ANALYTICS = f"{API}/analytics"
KYIV = "Europe/Kyiv"


async def add_entry(client, headers, logged_at: datetime, score: int = 4, **fields) -> dict:
    resp = await client.post(f"{API}/moods", json={"score": score, **fields}, headers=headers)
    assert resp.status_code == 201, resp.text
    entry = resp.json()
    await run_sql("UPDATE mood_entries SET logged_at = :at WHERE id = :id", at=logged_at, id=entry["id"])
    return entry


def utc(day: date, hour: int = 12, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)


def today_kyiv() -> date:
    return analytics_service.today_in(analytics_service.resolve_timezone(KYIV))


async def generate(client, headers, start: date, end: date, tz: str = KYIV):
    return await client.post(
        f"{ANALYTICS}/generate",
        json={"period_start": start.isoformat(), "period_end": end.isoformat(), "timezone": tz},
        headers=headers,
    )


@pytest.fixture
async def headers(client):
    return await auth_headers(client)


@pytest.fixture
async def other_headers(client):
    return await auth_headers(client, email="other@example.com")


# --- calendar -----------------------------------------------------------------------------------------


async def test_calendar_groups_by_local_day(client, headers):
    # 23:30 UTC on 9 November is already 10 November in Kyiv (UTC+2 in winter).
    await add_entry(client, headers, utc(date(2026, 11, 9), 23, 30), score=2, stress_level=4, sleep_hours=6)
    await add_entry(client, headers, utc(date(2026, 11, 10), 10), score=4, stress_level=2, sleep_hours=8)
    await add_entry(client, headers, utc(date(2026, 11, 20)), score=5)

    resp = await client.get(f"{ANALYTICS}/calendar", params={"month": "2026-11", "tz": KYIV}, headers=headers)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["month"] == "2026-11"
    assert body["timezone"] == KYIV
    assert body["days"] == [
        {"date": "2026-11-10", "entries_count": 2, "avg_score": 3.0, "avg_stress_level": 3.0, "avg_sleep_hours": 7.0},
        {"date": "2026-11-20", "entries_count": 1, "avg_score": 5.0, "avg_stress_level": None,
         "avg_sleep_hours": None},
    ]


async def test_calendar_in_utc_keeps_the_utc_day(client, headers):
    await add_entry(client, headers, utc(date(2026, 11, 9), 23, 30))

    resp = await client.get(f"{ANALYTICS}/calendar", params={"month": "2026-11", "tz": "UTC"}, headers=headers)

    assert [d["date"] for d in resp.json()["days"]] == ["2026-11-09"]


async def test_calendar_month_boundaries(client, headers):
    await add_entry(client, headers, utc(date(2026, 10, 31), 22, 30))  # 1 November 00:30 in Kyiv (UTC+2)
    await add_entry(client, headers, utc(date(2026, 11, 30), 22, 30))  # 1 December in Kyiv

    resp = await client.get(f"{ANALYTICS}/calendar", params={"month": "2026-11"}, headers=headers)

    assert [d["date"] for d in resp.json()["days"]] == ["2026-11-01"]


async def test_calendar_excludes_drafts(client, headers):
    """BR3: AI drafts stay out of statistics until confirmed."""
    entry = await add_entry(client, headers, utc(date(2026, 11, 5)))
    await run_sql("UPDATE mood_entries SET source = 'ai', status = 'draft' WHERE id = :id", id=entry["id"])

    resp = await client.get(f"{ANALYTICS}/calendar", params={"month": "2026-11"}, headers=headers)

    assert resp.json()["days"] == []


async def test_calendar_shows_only_own_entries(client, headers, other_headers):
    await add_entry(client, other_headers, utc(date(2026, 11, 5)))

    resp = await client.get(f"{ANALYTICS}/calendar", params={"month": "2026-11"}, headers=headers)

    assert resp.json()["days"] == []


@pytest.mark.parametrize("month", ["2026-13", "2026/11", "november", ""])
async def test_calendar_rejects_bad_month(client, headers, month):
    resp = await client.get(f"{ANALYTICS}/calendar", params={"month": month}, headers=headers)

    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "invalid_month"


async def test_unknown_timezone(client, headers):
    resp = await client.get(f"{ANALYTICS}/calendar", params={"month": "2026-11", "tz": "Mars/Base"}, headers=headers)

    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "invalid_timezone"


async def test_analytics_requires_auth(client):
    assert (await client.get(f"{ANALYTICS}/calendar", params={"month": "2026-11"})).status_code == 401
    assert (await client.get(f"{ANALYTICS}/trends")).status_code == 401
    assert (await client.get(f"{ANALYTICS}/reports")).status_code == 401


# --- trends -------------------------------------------------------------------------------------------


async def test_week_trend_points_and_summary(client, headers):
    today = today_kyiv()
    tag = await custom_tag(client, headers, "Спорт")
    await add_entry(client, headers, utc(today - timedelta(days=6), 9), score=2, stress_level=4)
    await add_entry(client, headers, utc(today - timedelta(days=2), 9), score=4, tag_ids=[tag])
    await add_entry(client, headers, utc(today - timedelta(days=2), 10), score=5, sleep_hours=8, tag_ids=[tag])
    await add_entry(client, headers, utc(today - timedelta(days=7), 9), score=1)  # outside the week

    resp = await client.get(f"{ANALYTICS}/trends", params={"period": "week"}, headers=headers)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["bucket"] == "day"
    assert body["start"] == (today - timedelta(days=6)).isoformat()
    assert body["end"] == today.isoformat()
    assert [(p["date"], p["entries_count"]) for p in body["points"]] == [
        ((today - timedelta(days=6)).isoformat(), 1),
        ((today - timedelta(days=2)).isoformat(), 2),
    ]
    summary = body["summary"]
    assert summary["entries_count"] == 3
    assert summary["days_with_entries"] == 2
    assert summary["avg_score"] == 3.67
    assert summary["avg_stress_level"] == 4.0
    assert summary["avg_sleep_hours"] == 8.0
    assert summary["score_distribution"] == {"1": 0, "2": 1, "3": 0, "4": 1, "5": 1}
    assert summary["top_tags"] == [{"tag_id": tag, "name": "Спорт", "entries_count": 2, "avg_score": 4.5}]


async def test_year_trend_is_by_month(client, headers):
    today = today_kyiv()
    first_of_month = today.replace(day=1)
    await add_entry(client, headers, utc(first_of_month, 9), score=2)
    await add_entry(client, headers, utc(first_of_month - timedelta(days=1), 9), score=4)  # previous month

    resp = await client.get(f"{ANALYTICS}/trends", params={"period": "year"}, headers=headers)

    body = resp.json()
    assert body["bucket"] == "month"
    assert all(p["date"].endswith("-01") for p in body["points"])
    assert [p["avg_score"] for p in body["points"]] == [4.0, 2.0]


async def test_empty_trend(client, headers):
    resp = await client.get(f"{ANALYTICS}/trends", params={"period": "month"}, headers=headers)

    body = resp.json()
    assert body["points"] == []
    assert body["summary"]["entries_count"] == 0
    assert body["summary"]["avg_score"] is None


async def test_trend_rejects_unknown_period(client, headers):
    resp = await client.get(f"{ANALYTICS}/trends", params={"period": "decade"}, headers=headers)

    assert resp.status_code == 422


# --- reports: BR4 -------------------------------------------------------------------------------------


async def test_report_needs_three_entries(client, headers):
    """BR4: fewer than 3 confirmed entries -> no report, and the client learns how many there are."""
    day = date(2026, 11, 2)
    await add_entry(client, headers, utc(day))
    await add_entry(client, headers, utc(day + timedelta(days=1)))
    draft = await add_entry(client, headers, utc(day + timedelta(days=2)))
    await run_sql("UPDATE mood_entries SET source = 'ai', status = 'draft' WHERE id = :id", id=draft["id"])

    resp = await generate(client, headers, day, day + timedelta(days=6))

    assert resp.status_code == 422
    error = resp.json()["error"]
    assert error["code"] == "insufficient_data"
    assert error["details"] == {"entries_count": 2, "required": 3}
    assert (await client.get(f"{ANALYTICS}/reports", headers=headers)).json()["total"] == 0


async def test_report_with_three_entries(client, headers):
    day = date(2026, 11, 2)
    for offset, score in enumerate([3, 4, 5]):
        await add_entry(client, headers, utc(day + timedelta(days=offset)), score=score, stress_level=2)

    resp = await generate(client, headers, day, day + timedelta(days=6))

    assert resp.status_code == 201, resp.text
    report = resp.json()
    assert report["period_start"] == "2026-11-02"
    assert report["period_end"] == "2026-11-08"
    assert report["timezone"] == KYIV
    assert report["entries_count"] == 3
    assert report["generator"] == report_text.GENERATOR
    assert report["stats"]["summary"]["avg_score"] == 4.0
    assert [d["date"] for d in report["stats"]["days"]] == ["2026-11-02", "2026-11-03", "2026-11-04"]
    assert "3 записи за 3 дні" in report["summary"]
    assert report["summary"].endswith(report_text.DISCLAIMER)


async def test_report_is_a_snapshot(client, headers):
    day = date(2026, 11, 2)
    entries = [await add_entry(client, headers, utc(day + timedelta(days=i)), score=4) for i in range(3)]
    report = (await generate(client, headers, day, day + timedelta(days=2))).json()

    await client.delete(f"{API}/moods/{entries[0]['id']}", headers=headers)

    again = (await client.get(f"{ANALYTICS}/reports/{report['id']}", headers=headers)).json()
    assert again["entries_count"] == 3
    assert again["summary"] == report["summary"]


async def test_report_summary_is_encrypted(client, headers):
    """BR6: the written summary is stored encrypted, bound to its owner."""
    day = date(2026, 11, 2)
    for i in range(3):
        await add_entry(client, headers, utc(day + timedelta(days=i)))
    report = (await generate(client, headers, day, day + timedelta(days=2))).json()

    row = (await run_sql(
        "SELECT encrypted_summary, user_id FROM analytical_reports WHERE id = :id", id=report["id"]
    )).one()
    assert "щоденнику".encode() not in bytes(row.encrypted_summary)
    assert decrypt(bytes(row.encrypted_summary), row.user_id.bytes) == report["summary"]


@pytest.mark.parametrize(
    ("start", "end", "code"),
    [
        (date(2025, 1, 1), date(2026, 1, 2), "period_too_long"),
        (None, None, "period_in_future"),
    ],
)
async def test_report_period_limits(client, headers, start, end, code):
    if start is None:
        start, end = today_kyiv(), today_kyiv() + timedelta(days=1)

    resp = await generate(client, headers, start, end)

    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == code


async def test_report_period_start_after_end(client, headers):
    resp = await generate(client, headers, date(2026, 11, 10), date(2026, 11, 1))

    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"


async def test_report_unknown_timezone(client, headers):
    resp = await generate(client, headers, date(2026, 11, 1), date(2026, 11, 2), tz="Nowhere/City")

    assert resp.json()["error"]["code"] == "invalid_timezone"


# --- reports: access ----------------------------------------------------------------------------------


async def _make_report(client, headers) -> dict:
    day = date(2026, 11, 2)
    for i in range(3):
        await add_entry(client, headers, utc(day + timedelta(days=i)))
    resp = await generate(client, headers, day, day + timedelta(days=2))
    assert resp.status_code == 201
    return resp.json()


async def test_list_and_delete_reports(client, headers):
    first = await _make_report(client, headers)
    second = (await generate(client, headers, date(2026, 11, 1), date(2026, 11, 30))).json()

    page = (await client.get(f"{ANALYTICS}/reports", headers=headers)).json()
    assert page["total"] == 2
    assert [r["id"] for r in page["items"]] == [second["id"], first["id"]]

    assert (await client.delete(f"{ANALYTICS}/reports/{first['id']}", headers=headers)).status_code == 204
    assert (await client.get(f"{ANALYTICS}/reports/{first['id']}", headers=headers)).status_code == 404
    assert (await client.get(f"{ANALYTICS}/reports", headers=headers)).json()["total"] == 1


async def test_other_users_reports_are_not_found(client, headers, other_headers):
    report = await _make_report(client, other_headers)

    get = await client.get(f"{ANALYTICS}/reports/{report['id']}", headers=headers)
    delete = await client.delete(f"{ANALYTICS}/reports/{report['id']}", headers=headers)

    assert get.status_code == 404
    assert get.json()["error"]["code"] == "report_not_found"
    assert delete.status_code == 404
    assert (await client.get(f"{ANALYTICS}/reports", headers=headers)).json()["total"] == 0
    assert (await client.get(f"{ANALYTICS}/reports", headers=other_headers)).json()["total"] == 1


# --- report text: BR2 ---------------------------------------------------------------------------------

CLINICAL = re.compile(
    r"депрес|розлад|тривожн|біполяр|діагноз|симптом|психіатр|терапі|ліку|ліки|патолог|клінічн", re.IGNORECASE
)


async def test_report_text_describes_patterns_without_clinical_terms(client, headers):
    day = date(2026, 11, 2)
    work = await custom_tag(client, headers, "Дедлайни")
    rest = await custom_tag(client, headers, "Прогулянки")
    # First half: low mood, short sleep, work. Second half: better mood, long sleep, rest.
    for i, (score, stress, sleep, tag) in enumerate([
        (2, 5, 5, work), (2, 4, 5.5, work), (3, 4, 6, work),
        (4, 2, 8, rest), (5, 1, 8.5, rest), (4, 2, 7.5, rest),
    ]):
        await add_entry(client, headers, utc(day + timedelta(days=i)), score=score, stress_level=stress,
                        sleep_hours=sleep, tag_ids=[tag])

    text = (await generate(client, headers, day, day + timedelta(days=5))).json()["summary"]

    assert "У другій половині періоду настрій був вищим" in text
    assert "Ближче до кінця періоду стрес знижувався." in text
    assert "У дні, коли сон тривав 7 годин і більше, настрій був вищим" in text
    assert "«Прогулянки»" in text and "«Дедлайни»" in text
    assert not CLINICAL.search(text)
    assert check_reply(text) is None


def test_report_text_plural_forms():
    assert [report_text.plural(n, "запис", "записи", "записів") for n in (1, 2, 5, 11, 21, 22, 25)] == [
        "запис", "записи", "записів", "записів", "запис", "записи", "записів"
    ]
    assert report_text.num(3.26) == "3,3"
    assert report_text.num(7.0) == "7"
