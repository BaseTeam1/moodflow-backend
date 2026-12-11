"""BR3: AI drafts. The companion reads a mood entry out of the conversation; it stays a draft, outside the
history, calendar, trends and reports, until the user confirms it (POST /moods/{id}/confirm)."""
from datetime import UTC, datetime, timedelta

import pytest

from app.core import companion_client
from app.core.companion_client import CompanionDraft, CompanionMood, CompanionUnavailable
from app.core.config import settings
from app.services.ai_service import DRAFT_TAG_IDS
from tests.conftest import API, auth_headers
from tests.test_ai import AI, CRISIS_TEXT, consenting_user, model, new_conversation, run_sql, send_ok  # noqa: F401

MOODS = f"{API}/moods"
ANALYTICS = f"{API}/analytics"


class FakeExtract:
    """Stands in for companion_client.get_draft."""

    def __init__(self):
        self.calls: list[dict] = []
        self.mood: CompanionMood | None = CompanionMood(
            score=2, stress_level=4, sleep_hours=5, tags=["study", "sleep"], note="Завтра іспит, багато напруги."
        )
        self.crisis = False
        self.fail = False

    async def __call__(self, turns, *, age_group, locale="uk"):
        self.calls.append({"turns": list(turns), "age_group": age_group})
        if self.fail:
            raise CompanionUnavailable
        return CompanionDraft(mood=self.mood, crisis=self.crisis, model="fake-x1")


@pytest.fixture
def extract(monkeypatch, model) -> FakeExtract:  # noqa: F811
    fake = FakeExtract()
    monkeypatch.setattr(companion_client, "get_draft", fake)
    return fake


@pytest.fixture
async def chat(client, extract):
    """A consenting user with one exchange in the active conversation."""
    headers = await consenting_user(client)
    conversation_id = await new_conversation(client, headers)
    await send_ok(client, headers, conversation_id, "Завтра іспит, весь день напружено, спала 5 годин")
    return headers, conversation_id


async def make_draft(client, headers, conversation_id) -> dict:
    resp = await client.post(f"{AI}/conversations/{conversation_id}/draft", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_draft_is_created_from_the_conversation(client, chat, extract):
    headers, conversation_id = chat
    body = await make_draft(client, headers, conversation_id)

    draft = body["draft"]
    assert draft["status"] == "draft" and draft["source"] == "ai"
    assert draft["score"] == 2 and draft["stress_level"] == 4 and draft["sleep_hours"] == 5
    assert draft["note"] == "Завтра іспит, багато напруги."
    assert {t["id"] for t in draft["tags"]} == {str(DRAFT_TAG_IDS["study"]), str(DRAFT_TAG_IDS["sleep"])}
    assert body["support_contacts"] == []
    # The model got the user's words, ending with a user message (the companion's last reply is dropped).
    turns = extract.calls[0]["turns"]
    assert turns[-1].role == "user" and "іспит" in turns[-1].content


async def test_draft_note_is_encrypted(client, chat, extract):
    headers, conversation_id = chat
    draft = (await make_draft(client, headers, conversation_id))["draft"]
    row = (await run_sql("SELECT encrypted_note FROM mood_entries WHERE id = :id", id=draft["id"])).one()
    assert b"\xd1\x96\xd1\x81\xd0\xbf\xd0\xb8\xd1\x82" not in row.encrypted_note  # "іспит" in UTF-8


async def test_draft_stays_out_of_history_calendar_and_reports(client, chat, extract):
    headers, conversation_id = chat
    await make_draft(client, headers, conversation_id)
    month = datetime.now(UTC).strftime("%Y-%m")

    assert (await client.get(MOODS, headers=headers)).json()["total"] == 0
    calendar = (await client.get(f"{ANALYTICS}/calendar", params={"month": month, "tz": "UTC"}, headers=headers)).json()
    assert calendar["days"] == []
    assert len((await client.get(f"{MOODS}/drafts", headers=headers)).json()) == 1


async def test_confirm_moves_draft_into_history(client, chat, extract):
    headers, conversation_id = chat
    draft = (await make_draft(client, headers, conversation_id))["draft"]

    resp = await client.post(f"{MOODS}/{draft['id']}/confirm", headers=headers)
    assert resp.status_code == 200, resp.text
    confirmed = resp.json()
    assert confirmed["status"] == "confirmed" and confirmed["score"] == 2
    # BR7: the 24-hour edit window starts at confirmation.
    editable_until = datetime.fromisoformat(confirmed["editable_until"])
    assert editable_until > datetime.now(UTC) + timedelta(hours=23)

    page = (await client.get(MOODS, headers=headers)).json()
    assert page["total"] == 1 and page["items"][0]["id"] == draft["id"]
    month = datetime.now(UTC).strftime("%Y-%m")
    calendar = (await client.get(f"{ANALYTICS}/calendar", params={"month": month, "tz": "UTC"}, headers=headers)).json()
    assert len(calendar["days"]) == 1
    assert (await client.get(f"{MOODS}/drafts", headers=headers)).json() == []


async def test_confirm_with_changes(client, chat, extract):
    headers, conversation_id = chat
    draft = (await make_draft(client, headers, conversation_id))["draft"]

    resp = await client.post(
        f"{MOODS}/{draft['id']}/confirm",
        json={"score": 4, "note": "Насправді все не так погано", "tag_ids": [str(DRAFT_TAG_IDS["rest"])]},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["score"] == 4 and body["note"] == "Насправді все не так погано"
    assert [t["id"] for t in body["tags"]] == [str(DRAFT_TAG_IDS["rest"])]
    assert body["stress_level"] == 4


async def test_confirm_with_crisis_note_returns_contacts(client, chat, extract):
    headers, conversation_id = chat
    draft = (await make_draft(client, headers, conversation_id))["draft"]
    resp = await client.post(f"{MOODS}/{draft['id']}/confirm", json={"note": CRISIS_TEXT}, headers=headers)
    assert resp.status_code == 200
    assert resp.json()["is_crisis_detected"] is True and resp.json()["support_contacts"]


async def test_confirmed_entry_cannot_be_confirmed_again(client, chat, extract):
    headers, conversation_id = chat
    draft = (await make_draft(client, headers, conversation_id))["draft"]
    await client.post(f"{MOODS}/{draft['id']}/confirm", headers=headers)
    resp = await client.post(f"{MOODS}/{draft['id']}/confirm", headers=headers)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "mood_entry_not_draft"


async def test_manual_entry_cannot_be_confirmed(client, chat, extract):
    headers, _ = chat
    entry = (await client.post(MOODS, json={"score": 3}, headers=headers)).json()
    resp = await client.post(f"{MOODS}/{entry['id']}/confirm", headers=headers)
    assert resp.status_code == 409


async def test_draft_cannot_be_patched(client, chat, extract):
    headers, conversation_id = chat
    draft = (await make_draft(client, headers, conversation_id))["draft"]
    resp = await client.patch(f"{MOODS}/{draft['id']}", json={"score": 5}, headers=headers)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "mood_entry_is_draft"


async def test_reject_is_delete(client, chat, extract):
    headers, conversation_id = chat
    draft = (await make_draft(client, headers, conversation_id))["draft"]
    assert (await client.delete(f"{MOODS}/{draft['id']}", headers=headers)).status_code == 204
    assert (await client.get(f"{MOODS}/drafts", headers=headers)).json() == []
    assert (await client.get(MOODS, headers=headers)).json()["total"] == 0


async def test_new_draft_replaces_the_previous_one(client, chat, extract):
    headers, conversation_id = chat
    first = (await make_draft(client, headers, conversation_id))["draft"]
    extract.mood = CompanionMood(score=4)
    second = (await make_draft(client, headers, conversation_id))["draft"]
    drafts = (await client.get(f"{MOODS}/drafts", headers=headers)).json()
    assert [d["id"] for d in drafts] == [second["id"]] and second["id"] != first["id"]


async def test_someone_elses_draft_is_404(client, chat, extract):
    headers, conversation_id = chat
    draft = (await make_draft(client, headers, conversation_id))["draft"]
    other = await auth_headers(client, email="other@example.com")
    assert (await client.post(f"{MOODS}/{draft['id']}/confirm", headers=other)).status_code == 404
    assert (await client.get(f"{MOODS}/drafts", headers=other)).json() == []
    other_chat = await client.post(f"{AI}/conversations/{conversation_id}/draft", headers=other)
    assert other_chat.status_code in (403, 404)


async def test_no_mood_gives_no_draft(client, chat, extract):
    headers, conversation_id = chat
    extract.mood = None
    body = await make_draft(client, headers, conversation_id)
    assert body["draft"] is None and body["support_contacts"] == []


async def test_model_crisis_gives_contacts_and_no_draft(client, chat, extract):
    headers, conversation_id = chat
    extract.crisis = True
    body = await make_draft(client, headers, conversation_id)
    assert body["draft"] is None and body["support_contacts"]
    assert (await client.get(f"{MOODS}/drafts", headers=headers)).json() == []


async def test_crisis_words_in_note_give_contacts_and_no_draft(client, chat, extract):
    headers, conversation_id = chat
    extract.mood = CompanionMood(score=1, note=CRISIS_TEXT)
    body = await make_draft(client, headers, conversation_id)
    assert body["draft"] is None and body["support_contacts"]


async def test_filtered_note_is_dropped(client, chat, extract):
    headers, conversation_id = chat
    extract.mood = CompanionMood(score=2, note="Деталі на https://example.com")
    draft = (await make_draft(client, headers, conversation_id))["draft"]
    assert draft["note"] is None and draft["score"] == 2


async def test_crisis_messages_are_not_sent_for_extraction(client, chat, extract):
    headers, conversation_id = chat
    await send_ok(client, headers, conversation_id, CRISIS_TEXT)
    await make_draft(client, headers, conversation_id)
    assert all(CRISIS_TEXT not in t.content for t in extract.calls[0]["turns"])


async def test_empty_conversation_is_422(client, extract):
    headers = await consenting_user(client)
    conversation_id = await new_conversation(client, headers)
    resp = await client.post(f"{AI}/conversations/{conversation_id}/draft", headers=headers)
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "draft_nothing_to_read"
    assert extract.calls == []


async def test_unavailable_model_is_503_and_refunds_the_message(client, chat, extract):
    headers, conversation_id = chat
    left = (await client.get(f"{AI}/status", headers=headers)).json()["messages_left_today"]
    extract.fail = True
    resp = await client.post(f"{AI}/conversations/{conversation_id}/draft", headers=headers)
    assert resp.status_code == 503
    assert (await client.get(f"{AI}/status", headers=headers)).json()["messages_left_today"] == left


async def test_draft_counts_towards_the_daily_limit(client, chat, extract):
    headers, conversation_id = chat
    left = (await client.get(f"{AI}/status", headers=headers)).json()["messages_left_today"]
    body = await make_draft(client, headers, conversation_id)
    assert body["messages_left_today"] == left - 1


async def test_draft_needs_consent(client, chat, extract):
    headers, conversation_id = chat
    await client.delete(f"{AI}/consent", headers=headers)
    resp = await client.post(f"{AI}/conversations/{conversation_id}/draft", headers=headers)
    assert resp.status_code == 403


async def test_deleting_the_conversation_keeps_the_draft(client, chat, extract):
    headers, conversation_id = chat
    await make_draft(client, headers, conversation_id)
    assert (await client.delete(f"{AI}/conversations/{conversation_id}", headers=headers)).status_code == 204
    assert len((await client.get(f"{MOODS}/drafts", headers=headers)).json()) == 1


def test_draft_tags_match_the_seeded_system_tags():
    assert set(DRAFT_TAG_IDS) == {"study", "work", "sleep", "social", "rest", "activity"}
    assert settings.COMPANION_HISTORY_LIMIT <= 20
