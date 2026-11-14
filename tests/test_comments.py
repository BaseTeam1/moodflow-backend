"""Card 27: comments on mood entries (BR1 crisis check, BR6 encryption, BR7 the way to extend an old entry)."""
import logging
import uuid

import pytest
from sqlalchemy import text

from app.core.crypto import decrypt
from tests.conftest import API, auth_headers, engine

MOODS = f"{API}/moods"
COMMENTS = f"{API}/comments"
CRISIS_TEXT = "Я більше не хочу жити"


@pytest.fixture
async def headers(client):
    return await auth_headers(client)


@pytest.fixture
async def other_headers(client):
    return await auth_headers(client, email="other@example.com")


async def run_sql(sql: str, **params):
    async with engine.begin() as conn:
        return await conn.execute(text(sql), params)


async def new_entry(client, headers) -> str:
    resp = await client.post(MOODS, json={"score": 3}, headers=headers)
    assert resp.status_code == 201
    return resp.json()["id"]


async def comment(client, headers, entry_id, body="Згадав ще одну річ"):
    return await client.post(f"{MOODS}/{entry_id}/comments", json={"text": body}, headers=headers)


async def comment_ok(client, headers, entry_id, body="Згадав ще одну річ") -> dict:
    resp = await comment(client, headers, entry_id, body)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def test_comment_is_added(client, headers):
    entry_id = await new_entry(client, headers)

    body = await comment_ok(client, headers, entry_id, "  Згадав ще одну річ  ")

    assert body["text"] == "Згадав ще одну річ"
    assert body["mood_entry_id"] == entry_id
    assert body["is_crisis_detected"] is False
    assert body["support_contacts"] == []


async def test_entry_older_than_24_hours_takes_comments(client, headers):
    """BR7: the old entry is locked for editing, but can still be extended."""
    entry_id = await new_entry(client, headers)
    await run_sql("UPDATE mood_entries SET created_at = now() - interval '30 days' WHERE id = :id", id=entry_id)

    assert (await client.patch(f"{MOODS}/{entry_id}", json={"score": 1}, headers=headers)).status_code == 409
    assert (await comment(client, headers, entry_id)).status_code == 201


@pytest.mark.parametrize("body", ["", "   ", "х" * 2001])
async def test_comment_text_is_validated(client, headers, body):
    entry_id = await new_entry(client, headers)
    resp = await comment(client, headers, entry_id, body)
    assert resp.status_code == 422


async def test_comment_is_encrypted_in_database(client, headers):
    entry_id = await new_entry(client, headers)
    created = await comment_ok(client, headers, entry_id, "Таємна думка")

    result = await run_sql("SELECT encrypted_text, user_id FROM mood_entry_comments WHERE id = :id", id=created["id"])
    blob, user_id = result.one()

    assert "Таємна думка".encode() not in bytes(blob)
    assert decrypt(bytes(blob), user_id.bytes) == "Таємна думка"


async def test_crisis_comment_returns_support_contacts(client, headers, caplog):
    entry_id = await new_entry(client, headers)

    with caplog.at_level(logging.WARNING):
        body = await comment_ok(client, headers, entry_id, CRISIS_TEXT)

    assert body["is_crisis_detected"] is True
    assert body["support_contacts"]
    assert body["id"] in caplog.text
    assert "хочу жити" not in caplog.text


async def test_list_is_oldest_first_and_per_entry(client, headers):
    entry_id = await new_entry(client, headers)
    other_entry = await new_entry(client, headers)
    first = await comment_ok(client, headers, entry_id, "перший")
    second = await comment_ok(client, headers, entry_id, "другий")
    await comment_ok(client, headers, other_entry, "з іншого запису")

    resp = await client.get(f"{MOODS}/{entry_id}/comments", headers=headers)

    assert resp.status_code == 200
    assert [c["id"] for c in resp.json()] == [first["id"], second["id"]]
    assert [c["text"] for c in resp.json()] == ["перший", "другий"]
    assert all(c["support_contacts"] == [] for c in resp.json())


async def test_comment_can_be_edited(client, headers):
    entry_id = await new_entry(client, headers)
    created = await comment_ok(client, headers, entry_id)

    resp = await client.patch(f"{COMMENTS}/{created['id']}", json={"text": "Виправив"}, headers=headers)

    assert resp.status_code == 200
    assert resp.json()["text"] == "Виправив"
    assert resp.json()["updated_at"] >= created["updated_at"]


async def test_edited_comment_is_checked_for_crisis_again(client, headers):
    entry_id = await new_entry(client, headers)
    created = await comment_ok(client, headers, entry_id)

    resp = await client.patch(f"{COMMENTS}/{created['id']}", json={"text": CRISIS_TEXT}, headers=headers)
    assert resp.json()["is_crisis_detected"] is True
    assert resp.json()["support_contacts"]

    resp = await client.patch(f"{COMMENTS}/{created['id']}", json={"text": "Вже краще"}, headers=headers)
    assert resp.json()["is_crisis_detected"] is False


async def test_comment_can_be_deleted(client, headers):
    entry_id = await new_entry(client, headers)
    created = await comment_ok(client, headers, entry_id)

    assert (await client.delete(f"{COMMENTS}/{created['id']}", headers=headers)).status_code == 204

    assert (await client.get(f"{MOODS}/{entry_id}/comments", headers=headers)).json() == []


async def test_deleting_entry_removes_its_comments(client, headers):
    entry_id = await new_entry(client, headers)
    created = await comment_ok(client, headers, entry_id)

    assert (await client.delete(f"{MOODS}/{entry_id}", headers=headers)).status_code == 204

    result = await run_sql("SELECT count(*) FROM mood_entry_comments WHERE id = :id", id=created["id"])
    assert result.scalar() == 0


async def test_other_users_entry_looks_missing(client, headers, other_headers):
    foreign_entry = await new_entry(client, other_headers)

    assert (await comment(client, headers, foreign_entry)).json()["error"]["code"] == "mood_entry_not_found"
    resp = await client.get(f"{MOODS}/{foreign_entry}/comments", headers=headers)
    assert resp.status_code == 404


@pytest.mark.parametrize(("method", "body"), [("PATCH", {"text": "чуже"}), ("DELETE", None)])
async def test_other_users_comment_looks_missing(client, headers, other_headers, method, body):
    foreign_entry = await new_entry(client, other_headers)
    foreign = await comment_ok(client, other_headers, foreign_entry)

    resp = await client.request(method, f"{COMMENTS}/{foreign['id']}", json=body, headers=headers)

    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "comment_not_found"


async def test_unknown_comment_is_404(client, headers):
    resp = await client.delete(f"{COMMENTS}/{uuid.uuid4()}", headers=headers)
    assert resp.status_code == 404


async def test_comments_require_authentication(client):
    assert (await client.get(f"{MOODS}/{uuid.uuid4()}/comments")).status_code == 401
