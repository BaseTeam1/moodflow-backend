"""Export (US-16), clearing the history (US-17) and deleting the account. Stage 8."""
import io
import json
from datetime import UTC, date, datetime, timedelta

import pytest
from openpyxl import load_workbook

from tests.conftest import API, auth_headers, login
from tests.test_moods import run_sql

ME = f"{API}/auth/me"


@pytest.fixture
async def headers(client):
    return await auth_headers(client)


async def add_entry(client, headers, score=4, note=None, tag_ids=None) -> dict:
    payload = {"score": score}
    if note is not None:
        payload["note"] = note
    if tag_ids:
        payload["tag_ids"] = tag_ids
    resp = await client.post(f"{API}/moods", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def add_report(client, headers):
    for score in (3, 4, 5):
        await add_entry(client, headers, score=score)
    today = date.today()
    resp = await client.post(
        f"{API}/analytics/generate",
        json={"period_start": (today - timedelta(days=2)).isoformat(), "period_end": today.isoformat(),
              "timezone": "UTC"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text


# --- export -------------------------------------------------------------------------------------------


async def test_export_without_entries(client, headers):
    resp = await client.get(f"{ME}/export", headers=headers)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "nothing_to_export"


async def test_export_json_has_everything_decrypted(client, headers):
    tag = (await client.post(f"{API}/tags", json={"name": "Музика"}, headers=headers)).json()
    entry = await add_entry(client, headers, score=2, note="Важкий день", tag_ids=[tag["id"]])
    await client.post(f"{API}/moods/{entry['id']}/comments", json={"text": "Увечері стало краще"}, headers=headers)

    resp = await client.get(f"{ME}/export", headers=headers)

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/json"
    assert 'attachment; filename="moodflow-' in resp.headers["content-disposition"]
    data = json.loads(resp.content)
    assert data["format_version"] == 1
    assert data["profile"]["email"] == "ivan@example.com"
    assert "hashed_password" not in json.dumps(data)
    assert data["custom_tags"] == [{"name": "Музика", "category": None}]
    [exported] = data["mood_entries"]
    assert exported["score"] == 2
    assert exported["note"] == "Важкий день"
    assert exported["tags"] == ["Музика"]
    assert [c["text"] for c in exported["comments"]] == ["Увечері стало краще"]
    assert data["reminders"]["enabled"] is False


async def test_export_csv(client, headers):
    await add_entry(client, headers, score=5, note='Сказали "молодець", день, супер')

    resp = await client.get(f"{ME}/export", params={"format": "csv"}, headers=headers)

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    text = resp.content.decode("utf-8")
    assert text.startswith("﻿")
    lines = text.lstrip("﻿").splitlines()
    assert lines[0] == "logged_at,score,stress_level,sleep_hours,tags,note"
    assert lines[1].endswith(',5,,,,"Сказали ""молодець"", день, супер"')


async def test_export_xlsx(client, headers):
    await add_entry(client, headers, score=4, note="Гарний день")

    resp = await client.get(f"{ME}/export", params={"format": "xlsx"}, headers=headers)

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert resp.headers["content-disposition"].endswith('.xlsx"')
    sheet = load_workbook(io.BytesIO(resp.content)).active
    rows = list(sheet.iter_rows(values_only=True))
    assert rows[0] == ("logged_at_utc", "score", "stress_level", "sleep_hours", "tags", "note")
    logged_at, score, stress, sleep, tags, note = rows[1]
    assert isinstance(logged_at, datetime)
    assert (score, stress, sleep, tags, note) == (4, None, None, None, "Гарний день")


async def test_export_xlsx_with_no_entries(client, headers):
    resp = await client.get(f"{ME}/export", params={"format": "xlsx"}, headers=headers)
    assert resp.status_code == 422


async def test_export_only_own_data(client, headers):
    await add_entry(client, headers, note="моє")
    other = await auth_headers(client, email="other@example.com")
    resp = await client.get(f"{ME}/export", headers=other)
    assert resp.status_code == 422


# --- clear history ------------------------------------------------------------------------------------


async def test_clear_history(client, headers):
    tag = (await client.post(f"{API}/tags", json={"name": "Музика"}, headers=headers)).json()
    await add_report(client, headers)
    entry = await add_entry(client, headers, tag_ids=[tag["id"]])
    await client.post(f"{API}/moods/{entry['id']}/comments", json={"text": "ще"}, headers=headers)
    other = await auth_headers(client, email="other@example.com")
    await add_entry(client, other)

    resp = await client.delete(f"{API}/moods", headers=headers)

    assert resp.status_code == 200
    assert resp.json() == {"deleted_entries": 4, "deleted_reports": 1}
    assert (await client.get(f"{API}/moods", headers=headers)).json()["total"] == 0
    assert (await client.get(f"{API}/analytics/reports", headers=headers)).json()["total"] == 0
    assert (await run_sql("SELECT count(*) FROM mood_entry_comments")).scalar() == 0
    # Tags and other users' entries stay.
    names = [t["name"] for t in (await client.get(f"{API}/tags", headers=headers)).json()]
    assert "Музика" in names
    assert (await client.get(f"{API}/moods", headers=other)).json()["total"] == 1


# --- delete account -----------------------------------------------------------------------------------


async def test_delete_account_needs_the_password(client, headers):
    resp = await client.post(f"{ME}/delete-account", json={"password": "wrong123"}, headers=headers)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_password"
    assert (await client.get(ME, headers=headers)).status_code == 200


async def test_delete_account_removes_everything(client, headers):
    await add_report(client, headers)
    await client.post(f"{API}/notifications/devices", json={"token": "t1", "platform": "android"}, headers=headers)
    await run_sql(
        "INSERT INTO ai_conversations (id, user_id, created_at) "
        "SELECT gen_random_uuid(), id, :now FROM users",
        now=datetime.now(UTC),
    )

    resp = await client.post(f"{ME}/delete-account", json={"password": "secret123"}, headers=headers)

    assert resp.status_code == 204
    assert (await client.get(ME, headers=headers)).status_code == 401
    assert (await login(client)).status_code == 401
    for table in ("users", "mood_entries", "analytical_reports", "device_tokens", "ai_conversations"):
        assert (await run_sql(f"SELECT count(*) FROM {table}")).scalar() == 0, table
    # The email can be used again.
    assert (await auth_headers(client)) is not None
