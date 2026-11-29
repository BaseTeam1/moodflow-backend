"""Stage 6: AI Mood Companion (BR1 crisis first, consent, under-14 ban, daily limit, encryption, post-filter)."""
import json
import logging

import httpx
import pytest
from sqlalchemy import text

from app.core import companion_client
from app.core.companion_client import ChatTurn, CompanionReply, CompanionUnavailable
from app.core.companion_filter import CRISIS_REPLY, FALLBACK_REPLY, check_reply
from app.core.config import settings
from app.core.crypto import decrypt
from tests.conftest import API, auth_headers, engine, years_ago

AI = f"{API}/ai"
CRISIS_TEXT = "Я більше не хочу жити"


class FakeModel:
    """Stands in for companion_client.get_reply and records what the backend sent."""

    def __init__(self):
        self.calls: list[dict] = []
        self.reply = "Звучить непросто. Розкажи більше?"
        self.crisis = False
        self.fail = False

    async def __call__(self, turns, *, age_group, locale="uk"):
        self.calls.append({"turns": list(turns), "age_group": age_group, "locale": locale})
        if self.fail:
            raise CompanionUnavailable
        return CompanionReply(reply=self.reply, crisis=self.crisis, model="fake-1")


@pytest.fixture
def model(monkeypatch) -> FakeModel:
    fake = FakeModel()
    monkeypatch.setattr(settings, "COMPANION_URL", "http://companion.test")
    monkeypatch.setattr(companion_client, "get_reply", fake)
    return fake


async def run_sql(sql: str, **params):
    async with engine.begin() as conn:
        return await conn.execute(text(sql), params)


async def consenting_user(client, **overrides) -> dict:
    headers = await auth_headers(client, **overrides)
    assert (await client.put(f"{AI}/consent", headers=headers)).status_code == 200
    return headers


async def new_conversation(client, headers) -> str:
    resp = await client.post(f"{AI}/conversations", headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def send(client, headers, conversation_id, content="Сьогодні важкий день"):
    return await client.post(f"{AI}/conversations/{conversation_id}/messages", json={"content": content}, headers=headers)


async def send_ok(client, headers, conversation_id, content="Сьогодні важкий день") -> dict:
    resp = await send(client, headers, conversation_id, content)
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.fixture
async def headers(client):
    return await consenting_user(client)


# --- access -------------------------------------------------------------------------------------------

async def test_status_before_consent(client, model):
    headers = await auth_headers(client)
    body = (await client.get(f"{AI}/status", headers=headers)).json()
    assert body == {
        "age_allowed": True,
        "consent_given_at": None,
        "service_configured": True,
        "daily_limit": settings.COMPANION_DAILY_LIMIT,
        "messages_left_today": settings.COMPANION_DAILY_LIMIT,
        "active_conversation_id": None,
    }


async def test_consent_is_required(client, model):
    headers = await auth_headers(client)
    resp = await client.post(f"{AI}/conversations", headers=headers)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "companion_consent_required"


async def test_under_14_cannot_use_companion(client, model):
    headers = await auth_headers(
        client, birth_date=years_ago(13).isoformat(), parent_email="parent@example.com", parent_consent_confirmed=True
    )
    resp = await client.put(f"{AI}/consent", headers=headers)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "companion_age_restricted"
    assert (await client.get(f"{AI}/status", headers=headers)).json()["age_allowed"] is False


async def test_teen_is_sent_as_teen(client, model):
    headers = await consenting_user(client, birth_date=years_ago(15).isoformat())
    conversation_id = await new_conversation(client, headers)
    await send_ok(client, headers, conversation_id)
    assert model.calls[0]["age_group"] == "teen"


async def test_withdrawn_consent_blocks_sending_but_keeps_history(client, headers, model):
    conversation_id = await new_conversation(client, headers)
    await send_ok(client, headers, conversation_id)

    body = (await client.delete(f"{AI}/consent", headers=headers)).json()
    assert body["consent_given_at"] is None

    resp = await send(client, headers, conversation_id)
    assert resp.status_code == 403
    messages = await client.get(f"{AI}/conversations/{conversation_id}/messages", headers=headers)
    assert messages.json()["total"] == 2


async def test_service_not_configured_is_503(client, headers, monkeypatch):
    monkeypatch.setattr(settings, "COMPANION_URL", "")
    conversation_id = await new_conversation(client, headers)
    resp = await send(client, headers, conversation_id)
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "companion_unavailable"


# --- conversations ------------------------------------------------------------------------------------

async def test_new_conversation_ends_the_previous_one(client, headers, model):
    first = await new_conversation(client, headers)
    second = await new_conversation(client, headers)

    current = (await client.get(f"{AI}/conversations/current", headers=headers)).json()
    assert current["id"] == second and current["ended_at"] is None

    resp = await send(client, headers, first)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "conversation_ended"
    assert (await client.get(f"{AI}/conversations/{first}/messages", headers=headers)).status_code == 200


async def test_no_current_conversation_is_404(client, headers):
    resp = await client.get(f"{AI}/conversations/current", headers=headers)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "conversation_not_found"


async def test_other_users_conversation_is_404(client, headers, model):
    conversation_id = await new_conversation(client, headers)
    other = await consenting_user(client, email="other@example.com")

    assert (await send(client, other, conversation_id)).status_code == 404
    assert (await client.get(f"{AI}/conversations/{conversation_id}/messages", headers=other)).status_code == 404
    assert (await client.delete(f"{AI}/conversations/{conversation_id}", headers=other)).status_code == 404


async def test_delete_one_and_all(client, headers, model):
    first = await new_conversation(client, headers)
    await send_ok(client, headers, first)
    second = await new_conversation(client, headers)

    assert (await client.delete(f"{AI}/conversations/{first}", headers=headers)).status_code == 204
    count = await run_sql("SELECT count(*) FROM ai_messages")
    assert count.scalar() == 0
    assert (await client.delete(f"{AI}/conversations", headers=headers)).status_code == 204
    assert (await client.get(f"{AI}/conversations/{second}/messages", headers=headers)).status_code == 404


# --- messages -----------------------------------------------------------------------------------------

async def test_exchange_is_stored_encrypted(client, headers, model):
    conversation_id = await new_conversation(client, headers)

    body = await send_ok(client, headers, conversation_id, "  Таємна думка  ")

    assert body["user_message"]["content"] == "Таємна думка"
    assert body["user_message"]["role"] == "user"
    assert body["reply"]["content"] == model.reply
    assert body["reply"]["role"] == "assistant"
    assert body["support_contacts"] == []
    assert body["messages_left_today"] == settings.COMPANION_DAILY_LIMIT - 1

    rows = (await run_sql("SELECT encrypted_content, user_id, model FROM ai_messages ORDER BY created_at")).all()
    assert "Таємна думка".encode() not in bytes(rows[0][0])
    assert decrypt(bytes(rows[0][0]), rows[0][1].bytes) == "Таємна думка"
    assert rows[1][2] == "fake-1"


async def test_messages_are_listed_newest_first(client, headers, model):
    conversation_id = await new_conversation(client, headers)
    await send_ok(client, headers, conversation_id, "перше")
    await send_ok(client, headers, conversation_id, "друге")

    page = (await client.get(f"{AI}/conversations/{conversation_id}/messages?limit=3", headers=headers)).json()

    assert page["total"] == 4
    assert [m["role"] for m in page["items"]] == ["assistant", "user", "assistant"]
    assert page["items"][1]["content"] == "друге"


async def test_model_gets_history_without_identity(client, headers, model):
    conversation_id = await new_conversation(client, headers)
    await send_ok(client, headers, conversation_id, "перше")
    await send_ok(client, headers, conversation_id, "друге")

    turns = model.calls[1]["turns"]
    assert [(t.role, t.content) for t in turns] == [
        ("user", "перше"),
        ("assistant", model.reply),
        ("user", "друге"),
    ]
    assert model.calls[1]["age_group"] == "adult"


async def test_history_is_capped(client, headers, model, monkeypatch):
    monkeypatch.setattr(settings, "COMPANION_HISTORY_LIMIT", 3)
    conversation_id = await new_conversation(client, headers)
    for i in range(3):
        await send_ok(client, headers, conversation_id, f"повідомлення {i}")

    turns = model.calls[-1]["turns"]
    assert len(turns) == 3
    assert turns[-1].content == "повідомлення 2"


async def test_crisis_message_never_reaches_the_model(client, headers, model, caplog):
    conversation_id = await new_conversation(client, headers)

    with caplog.at_level(logging.WARNING):
        body = await send_ok(client, headers, conversation_id, CRISIS_TEXT)

    assert model.calls == []
    assert body["reply"]["content"] == CRISIS_REPLY
    assert body["reply"]["is_crisis_flag"] is True
    assert body["user_message"]["is_crisis_flag"] is True
    assert body["support_contacts"]
    assert body["messages_left_today"] == settings.COMPANION_DAILY_LIMIT
    assert "хочу жити" not in caplog.text

    # Nor later, as history.
    await send_ok(client, headers, conversation_id, "дякую")
    sent = [t.content for t in model.calls[0]["turns"]]
    assert sent == ["дякую"]


async def test_crisis_message_is_not_blocked_by_the_limit(client, headers, model, monkeypatch):
    monkeypatch.setattr(settings, "COMPANION_DAILY_LIMIT", 1)
    conversation_id = await new_conversation(client, headers)
    await send_ok(client, headers, conversation_id)
    assert (await send(client, headers, conversation_id)).status_code == 429

    body = await send_ok(client, headers, conversation_id, CRISIS_TEXT)
    assert body["support_contacts"]


async def test_model_crisis_flag_shows_support_contacts(client, headers, model):
    model.crisis = True
    conversation_id = await new_conversation(client, headers)

    body = await send_ok(client, headers, conversation_id)

    assert body["reply"]["is_crisis_flag"] is True
    assert body["user_message"]["is_crisis_flag"] is False
    assert body["support_contacts"]


async def test_crisis_words_in_reply_show_support_contacts(client, headers, model):
    model.reply = "Якщо з'являються думки про самогубство, важливо не залишатися з ними наодинці."
    conversation_id = await new_conversation(client, headers)
    body = await send_ok(client, headers, conversation_id)
    assert body["reply"]["is_crisis_flag"] is True
    assert body["support_contacts"]


async def test_filtered_reply_is_replaced(client, headers, model):
    model.reply = "Схоже, у тебе депресія, варто пити антидепресанти."
    conversation_id = await new_conversation(client, headers)

    body = await send_ok(client, headers, conversation_id)

    assert body["reply"]["content"] == FALLBACK_REPLY
    stored = await run_sql("SELECT model FROM ai_messages WHERE role = 'assistant'")
    assert stored.scalar() == "backend:filtered"


async def test_daily_limit(client, headers, model, monkeypatch):
    monkeypatch.setattr(settings, "COMPANION_DAILY_LIMIT", 2)
    conversation_id = await new_conversation(client, headers)
    await send_ok(client, headers, conversation_id)
    body = await send_ok(client, headers, conversation_id)
    assert body["messages_left_today"] == 0

    resp = await send(client, headers, conversation_id)
    assert resp.status_code == 429
    assert resp.json()["error"]["code"] == "companion_daily_limit"


async def test_deleting_chats_does_not_reset_the_limit(client, headers, model, monkeypatch):
    monkeypatch.setattr(settings, "COMPANION_DAILY_LIMIT", 1)
    conversation_id = await new_conversation(client, headers)
    await send_ok(client, headers, conversation_id)
    await client.delete(f"{AI}/conversations", headers=headers)

    conversation_id = await new_conversation(client, headers)
    assert (await send(client, headers, conversation_id)).status_code == 429


async def test_limit_resets_on_a_new_day(client, headers, model, monkeypatch):
    monkeypatch.setattr(settings, "COMPANION_DAILY_LIMIT", 1)
    conversation_id = await new_conversation(client, headers)
    await send_ok(client, headers, conversation_id)
    await run_sql("UPDATE users SET ai_usage_date = ai_usage_date - 1")

    assert (await send(client, headers, conversation_id)).status_code == 201


async def test_model_failure_is_503_and_not_counted(client, headers, model):
    model.fail = True
    conversation_id = await new_conversation(client, headers)

    resp = await send(client, headers, conversation_id)

    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "companion_unavailable"
    assert (await run_sql("SELECT count(*) FROM ai_messages")).scalar() == 0
    status = (await client.get(f"{AI}/status", headers=headers)).json()
    assert status["messages_left_today"] == settings.COMPANION_DAILY_LIMIT


@pytest.mark.parametrize("content", ["", "   ", "х" * 2001])
async def test_message_is_validated(client, headers, model, content):
    conversation_id = await new_conversation(client, headers)
    assert (await send(client, headers, conversation_id, content)).status_code == 422


# --- HTTP client (contract) ---------------------------------------------------------------------------

def _mock_service(monkeypatch, handler):
    monkeypatch.setattr(settings, "COMPANION_URL", "http://companion.test")
    monkeypatch.setattr(settings, "COMPANION_API_KEY", "key-0123456789abcdef")
    monkeypatch.setattr(
        companion_client,
        "_http_client",
        lambda: httpx.AsyncClient(base_url="http://companion.test", transport=httpx.MockTransport(handler)),
    )


async def test_client_sends_contract_request(monkeypatch):
    seen = {}

    def handler(request: httpx.Request):
        seen["path"] = request.url.path
        seen["key"] = request.headers.get("X-Companion-Key")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"reply": "Привіт", "crisis": False, "model": "m1", "extra": 1})

    _mock_service(monkeypatch, handler)
    result = await companion_client.get_reply([ChatTurn("user", "Привіт")], age_group="teen")

    assert result == CompanionReply(reply="Привіт", crisis=False, model="m1")
    assert seen["path"] == "/v1/reply"
    assert seen["key"] == "key-0123456789abcdef"
    assert set(seen["body"]) == {"request_id", "locale", "age_group", "messages"}
    assert seen["body"]["messages"] == [{"role": "user", "content": "Привіт"}]
    assert seen["body"]["age_group"] == "teen"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(503, json={"error": {"code": "model_unavailable", "message": "down"}}),
        httpx.Response(200, json={"reply": "", "crisis": False, "model": "m1"}),
        httpx.Response(200, text="not json"),
    ],
)
async def test_client_bad_answers_are_unavailable(monkeypatch, response):
    _mock_service(monkeypatch, lambda request: response)
    with pytest.raises(CompanionUnavailable):
        await companion_client.get_reply([ChatTurn("user", "Привіт")], age_group="adult")


async def test_client_connection_error_is_unavailable(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("refused")

    _mock_service(monkeypatch, handler)
    with pytest.raises(CompanionUnavailable):
        await companion_client.get_reply([ChatTurn("user", "Привіт")], age_group="adult")


# --- post-filter --------------------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        ("Зайди на https://example.com", "link"),
        ("Подзвони на +380 44 123 45 67", "phone"),
        ("У тебе, схоже, депресія.", "diagnosis"),
        ("You have an anxiety disorder.", "diagnosis"),
        ("Спробуй 50 мг цього засобу", "medication"),
        # BUG-005 (BAS-108): verdicts and named drugs that used to pass
        ("Ти страждаєш на депресію", "diagnosis"),
        ("Твій діагноз — біполярний розлад", "diagnosis"),
        ("Схоже, це тривожний розлад", "diagnosis"),
        ("You seem to suffer from depression", "diagnosis"),
        ("Тобі допоможе сертралін", "medication"),
        ("Схоже, сьогодні був важкий день.", None),
        ("Я не лікар і не ставлю діагнозів, але можу вислухати.", None),
        ("Депресія буває в багатьох людей, і про неї можна говорити.", None),
        ("Спробуй подихати 4 секунди на вдих і 6 на видих.", None),
    ],
)
def test_reply_filter(reply, reason):
    assert check_reply(reply) == reason
