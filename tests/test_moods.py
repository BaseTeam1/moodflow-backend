"""US-19 mood entry, US-24 history, card 26 (24-hour edit lock), card 35 (data isolation), BR1, BR3, BR6, BR7."""
import logging
import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.core.crypto import DecryptionError, decrypt
from tests.conftest import API, auth_headers, engine

MOODS = f"{API}/moods"
CRISIS_NOTE = "Я більше не хочу жити"


async def create(client, headers, **overrides):
    return await client.post(MOODS, json={"score": 4, **overrides}, headers=headers)


async def create_ok(client, headers, **overrides) -> dict:
    resp = await create(client, headers, **overrides)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def custom_tag(client, headers, name="Кава") -> str:
    resp = await client.post(f"{API}/tags", json={"name": name}, headers=headers)
    assert resp.status_code == 201
    return resp.json()["id"]


async def system_tag(client, headers) -> str:
    resp = await client.get(f"{API}/tags", headers=headers)
    return next(tag["id"] for tag in resp.json() if tag["is_system"])


async def run_sql(sql: str, **params):
    async with engine.begin() as conn:
        return await conn.execute(text(sql), params)


async def age_entry(entry_id: str, age: str):
    await run_sql(f"UPDATE mood_entries SET created_at = now() - interval '{age}' WHERE id = :id", id=entry_id)


@pytest.fixture
async def headers(client):
    return await auth_headers(client)


@pytest.fixture
async def other_headers(client):
    return await auth_headers(client, email="other@example.com")


# --- US-19: creating an entry --------------------------------------------------------


async def test_create_entry_with_only_score(client, headers):
    entry = await create_ok(client, headers, score=3)

    assert entry["score"] == 3
    assert entry["note"] is None
    assert entry["source"] == "manual"
    assert entry["status"] == "confirmed"
    assert entry["is_crisis_detected"] is False
    assert entry["tags"] == []
    assert entry["support_contacts"] == []


async def test_create_entry_with_all_fields(client, headers):
    tag_id = await system_tag(client, headers)
    entry = await create_ok(client, headers, note="Гарний день", stress_level=2, sleep_hours=7.5, tag_ids=[tag_id])

    assert entry["note"] == "Гарний день"
    assert entry["stress_level"] == 2
    assert entry["sleep_hours"] == 7.5
    assert [tag["id"] for tag in entry["tags"]] == [tag_id]


async def test_logged_at_and_edit_deadline_are_set_by_server(client, headers):
    before = datetime.now(UTC)
    entry = await create_ok(client, headers, logged_at="2020-01-01T00:00:00Z", source="ai", status="draft")
    logged_at = datetime.fromisoformat(entry["logged_at"])

    assert logged_at >= before
    assert datetime.fromisoformat(entry["editable_until"]) == logged_at + timedelta(hours=24)
    assert entry["source"] == "manual"
    assert entry["status"] == "confirmed"


async def test_create_requires_score(client, headers):
    resp = await client.post(MOODS, json={"note": "без настрою"}, headers=headers)
    assert resp.status_code == 422


@pytest.mark.parametrize(
    "field",
    [
        {"score": 0},
        {"score": 6},
        {"score": 2.5},
        {"stress_level": 0},
        {"stress_level": 6},
        {"sleep_hours": -1},
        {"sleep_hours": 24.5},
        {"note": "х" * 2001},
    ],
)
async def test_create_rejects_invalid_values(client, headers, field):
    resp = await create(client, headers, **field)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"


async def test_note_at_length_limit_is_accepted(client, headers):
    assert len((await create_ok(client, headers, note="х" * 2000))["note"]) == 2000


async def test_blank_note_is_stored_as_empty(client, headers):
    entry = await create_ok(client, headers, note="   ")

    assert entry["note"] is None
    result = await run_sql("SELECT encrypted_note FROM mood_entries WHERE id = :id", id=entry["id"])
    assert result.scalar() is None


async def test_create_rejects_another_users_tag(client, headers, other_headers):
    foreign_tag = await custom_tag(client, other_headers)

    resp = await create(client, headers, tag_ids=[foreign_tag])

    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "tag_not_found"


async def test_create_rejects_unknown_tag(client, headers):
    resp = await create(client, headers, tag_ids=[str(uuid.uuid4())])
    assert resp.status_code == 404


async def test_repeated_tag_is_stored_once(client, headers):
    tag_id = await system_tag(client, headers)
    entry = await create_ok(client, headers, tag_ids=[tag_id, tag_id])
    assert len(entry["tags"]) == 1


async def test_moods_require_authentication(client):
    assert (await client.get(MOODS)).status_code == 401
    assert (await client.post(MOODS, json={"score": 3})).status_code == 401


# --- BR6: encryption at rest ---------------------------------------------------------


async def test_note_is_encrypted_in_database(client, headers):
    note = "Дуже особиста нотатка"
    entry = await create_ok(client, headers, note=note)

    result = await run_sql("SELECT encrypted_note, user_id FROM mood_entries WHERE id = :id", id=entry["id"])
    blob, user_id = result.one()

    assert note.encode() not in bytes(blob)
    assert decrypt(bytes(blob), user_id.bytes) == note
    with pytest.raises(DecryptionError):
        decrypt(bytes(blob), uuid.uuid4().bytes)


# --- BR1: crisis check ---------------------------------------------------------------


async def test_crisis_note_is_saved_and_returns_support_contacts(client, headers):
    entry = await create_ok(client, headers, note=CRISIS_NOTE)

    assert entry["is_crisis_detected"] is True
    assert entry["note"] == CRISIS_NOTE
    assert entry["support_contacts"]
    assert {"name", "phone", "hours"} <= entry["support_contacts"][0].keys()


async def test_crisis_contacts_are_only_in_the_triggering_response(client, headers):
    entry = await create_ok(client, headers, note=CRISIS_NOTE)

    resp = await client.get(f"{MOODS}/{entry['id']}", headers=headers)

    assert resp.json()["is_crisis_detected"] is True
    assert resp.json()["support_contacts"] == []


async def test_crisis_log_does_not_contain_user_text(client, headers, caplog):
    with caplog.at_level(logging.WARNING):
        entry = await create_ok(client, headers, note=CRISIS_NOTE)

    assert entry["id"] in caplog.text
    assert "хочу жити" not in caplog.text


async def test_crisis_flag_follows_edited_note(client, headers):
    entry = await create_ok(client, headers, note="Звичайний день")

    resp = await client.patch(f"{MOODS}/{entry['id']}", json={"note": CRISIS_NOTE}, headers=headers)
    assert resp.json()["is_crisis_detected"] is True
    assert resp.json()["support_contacts"]

    resp = await client.patch(f"{MOODS}/{entry['id']}", json={"note": "Вже краще"}, headers=headers)
    assert resp.json()["is_crisis_detected"] is False
    assert resp.json()["support_contacts"] == []


async def test_patch_without_note_keeps_crisis_flag(client, headers):
    entry = await create_ok(client, headers, note=CRISIS_NOTE)

    resp = await client.patch(f"{MOODS}/{entry['id']}", json={"score": 2}, headers=headers)

    assert resp.json()["is_crisis_detected"] is True
    assert resp.json()["note"] == CRISIS_NOTE


# --- US-24: history ------------------------------------------------------------------


async def test_list_is_empty_for_new_user(client, headers):
    resp = await client.get(MOODS, headers=headers)
    assert resp.json() == {"items": [], "total": 0, "limit": 20, "offset": 0}


async def test_list_is_newest_first_and_decrypts_notes(client, headers):
    first = await create_ok(client, headers, note="перший")
    second = await create_ok(client, headers, note="другий")

    items = (await client.get(MOODS, headers=headers)).json()["items"]

    assert [item["id"] for item in items] == [second["id"], first["id"]]
    assert [item["note"] for item in items] == ["другий", "перший"]


async def test_list_paginates(client, headers):
    created = [await create_ok(client, headers) for _ in range(3)]

    body = (await client.get(MOODS, params={"limit": 1, "offset": 1}, headers=headers)).json()

    assert body["total"] == 3
    assert [item["id"] for item in body["items"]] == [created[1]["id"]]


async def test_list_filters_by_period_with_exclusive_end(client, headers):
    entry = await create_ok(client, headers)
    logged_at = datetime.fromisoformat(entry["logged_at"])
    hour = timedelta(hours=1)

    async def total(**params):
        resp = await client.get(MOODS, params=params, headers=headers)
        assert resp.status_code == 200
        return resp.json()["total"]

    assert await total(logged_from=(logged_at - hour).isoformat(), logged_to=(logged_at + hour).isoformat()) == 1
    assert await total(logged_from=logged_at.isoformat()) == 1
    assert await total(logged_to=logged_at.isoformat()) == 0
    assert await total(logged_from=(logged_at + hour).isoformat()) == 0


async def test_period_filter_respects_utc_offset(client, headers):
    entry = await create_ok(client, headers)
    kyiv = timezone(timedelta(hours=3))
    start = datetime.fromisoformat(entry["logged_at"]).astimezone(kyiv) - timedelta(minutes=1)

    resp = await client.get(MOODS, params={"logged_from": start.isoformat()}, headers=headers)

    assert resp.json()["total"] == 1


async def test_period_filter_rejects_time_without_offset(client, headers):
    resp = await client.get(MOODS, params={"logged_from": "2026-01-01T00:00:00"}, headers=headers)
    assert resp.status_code == 422


async def test_list_filters_by_any_of_several_tags(client, headers):
    tag_a = await custom_tag(client, headers, "А")
    tag_b = await custom_tag(client, headers, "Б")
    with_a = await create_ok(client, headers, tag_ids=[tag_a])
    with_b = await create_ok(client, headers, tag_ids=[tag_b])
    await create_ok(client, headers)

    only_a = await client.get(MOODS, params={"tag_id": tag_a}, headers=headers)
    both = await client.get(MOODS, params={"tag_id": [tag_a, tag_b]}, headers=headers)

    assert [item["id"] for item in only_a.json()["items"]] == [with_a["id"]]
    assert {item["id"] for item in both.json()["items"]} == {with_a["id"], with_b["id"]}


async def test_draft_is_hidden_from_history(client, headers):
    """BR3: AI drafts stay out of the history until the user confirms them."""
    entry = await create_ok(client, headers)
    await run_sql("UPDATE mood_entries SET source = 'ai', status = 'draft' WHERE id = :id", id=entry["id"])

    assert (await client.get(MOODS, headers=headers)).json()["total"] == 0


# --- Card 26, BR7: editing within 24 hours -------------------------------------------


async def test_update_changes_only_sent_fields(client, headers):
    tag_id = await system_tag(client, headers)
    entry = await create_ok(client, headers, note="нотатка", stress_level=2, tag_ids=[tag_id])

    resp = await client.patch(f"{MOODS}/{entry['id']}", json={"score": 1}, headers=headers)

    assert resp.status_code == 200
    body = resp.json()
    assert body["score"] == 1
    assert body["note"] == "нотатка"
    assert body["stress_level"] == 2
    assert [tag["id"] for tag in body["tags"]] == [tag_id]
    assert datetime.fromisoformat(body["updated_at"]) > datetime.fromisoformat(entry["updated_at"])


async def test_update_clears_optional_fields(client, headers):
    entry = await create_ok(client, headers, note="нотатка", stress_level=2)

    resp = await client.patch(f"{MOODS}/{entry['id']}", json={"note": None, "stress_level": None}, headers=headers)

    assert resp.json()["note"] is None
    assert resp.json()["stress_level"] is None


async def test_update_replaces_tags(client, headers):
    old_tag = await custom_tag(client, headers, "Старий")
    new_tag = await custom_tag(client, headers, "Новий")
    entry = await create_ok(client, headers, tag_ids=[old_tag])

    resp = await client.patch(f"{MOODS}/{entry['id']}", json={"tag_ids": [new_tag]}, headers=headers)
    assert [tag["id"] for tag in resp.json()["tags"]] == [new_tag]

    resp = await client.patch(f"{MOODS}/{entry['id']}", json={"tag_ids": []}, headers=headers)
    assert resp.json()["tags"] == []


@pytest.mark.parametrize("field", [{"score": None}, {"tag_ids": None}, {"score": 9}])
async def test_update_rejects_invalid_values(client, headers, field):
    entry = await create_ok(client, headers)
    resp = await client.patch(f"{MOODS}/{entry['id']}", json=field, headers=headers)
    assert resp.status_code == 422


async def test_entry_is_editable_just_before_24_hours(client, headers):
    entry = await create_ok(client, headers)
    await age_entry(entry["id"], "23 hours 59 minutes")

    resp = await client.patch(f"{MOODS}/{entry['id']}", json={"score": 1}, headers=headers)

    assert resp.status_code == 200


async def test_entry_is_locked_after_24_hours(client, headers):
    entry = await create_ok(client, headers, score=4)
    await age_entry(entry["id"], "24 hours 1 minute")

    resp = await client.patch(f"{MOODS}/{entry['id']}", json={"score": 1}, headers=headers)

    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "mood_entry_locked"
    assert (await client.get(f"{MOODS}/{entry['id']}", headers=headers)).json()["score"] == 4


async def test_old_entry_can_still_be_deleted(client, headers):
    entry = await create_ok(client, headers)
    await age_entry(entry["id"], "30 days")

    resp = await client.delete(f"{MOODS}/{entry['id']}", headers=headers)

    assert resp.status_code == 204


# --- Deleting and cascades -----------------------------------------------------------


async def test_delete_removes_entry_but_keeps_tag(client, headers):
    tag_id = await custom_tag(client, headers)
    entry = await create_ok(client, headers, tag_ids=[tag_id])

    assert (await client.delete(f"{MOODS}/{entry['id']}", headers=headers)).status_code == 204

    assert (await client.get(f"{MOODS}/{entry['id']}", headers=headers)).status_code == 404
    tags = (await client.get(f"{API}/tags", headers=headers)).json()
    assert tag_id in [tag["id"] for tag in tags]


async def test_deleted_tag_disappears_from_entries(client, headers):
    tag_id = await custom_tag(client, headers)
    entry = await create_ok(client, headers, tag_ids=[tag_id])

    assert (await client.delete(f"{API}/tags/{tag_id}", headers=headers)).status_code == 204

    assert (await client.get(f"{MOODS}/{entry['id']}", headers=headers)).json()["tags"] == []


async def test_deleting_user_removes_their_entries(client, headers):
    entry = await create_ok(client, headers)

    await run_sql("DELETE FROM users")

    result = await run_sql("SELECT count(*) FROM mood_entries WHERE id = :id", id=entry["id"])
    assert result.scalar() == 0


# --- Card 35: data isolation ---------------------------------------------------------


async def test_list_contains_only_own_entries(client, headers, other_headers):
    await create_ok(client, other_headers)
    assert (await client.get(MOODS, headers=headers)).json()["total"] == 0


@pytest.mark.parametrize(
    ("method", "body"),
    [("GET", None), ("PATCH", {"score": 1}), ("DELETE", None)],
)
async def test_other_users_entry_looks_missing(client, headers, other_headers, method, body):
    entry = await create_ok(client, other_headers)

    resp = await client.request(method, f"{MOODS}/{entry['id']}", json=body, headers=headers)

    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "mood_entry_not_found"
    assert (await client.get(f"{MOODS}/{entry['id']}", headers=other_headers)).status_code == 200
