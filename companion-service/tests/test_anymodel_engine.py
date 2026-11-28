import json
import logging
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from companion.engine import AnyModelEngine, build_engine
from companion.main import Settings, create_app
from companion.prompts import PROMPT_VERSION
from companion.schemas import Message, ReplyRequest

COMPANION_KEY = "test-key-0123456789abcdef"
UPSTREAM_KEY = "sk-test-upstream-key"


def _request(**overrides) -> ReplyRequest:
    data = {
        "request_id": uuid.uuid4(),
        "locale": "uk",
        "age_group": "adult",
        "messages": [Message(role="user", content="Сьогодні важкий день.")],
    }
    data.update(overrides)
    return ReplyRequest(**data)


def _chat_completion(content: str) -> dict:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": "am/nemotron-3-ultra-550b-a55b",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
    }


def _make_engine(handler, **kwargs) -> AnyModelEngine:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False)
    return AnyModelEngine(api_key=UPSTREAM_KEY, client=client, **kwargs)


def test_build_engine_anymodel(monkeypatch):
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    engine = build_engine("anymodel", api_key=UPSTREAM_KEY)
    assert isinstance(engine, AnyModelEngine)
    assert engine.name == "anymodel"
    assert engine.model == f"am/nemotron-3-ultra-550b-a55b/{PROMPT_VERSION}"
    assert len(engine.model) <= 100


def test_build_engine_anymodel_requires_api_key():
    with pytest.raises(ValueError, match="ANYMODEL_API_KEY"):
        build_engine("anymodel", api_key="")


def test_build_engine_unknown_raises():
    with pytest.raises(ValueError, match="Unknown COMPANION_ENGINE"):
        build_engine("unknown")


def test_model_name_clamped_to_100_chars(monkeypatch):
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    long_id = "org/" + "x" * 120
    engine = build_engine("anymodel", api_key=UPSTREAM_KEY, model=long_id)
    assert len(engine.model) == 100
    assert engine.model.endswith(f"/{PROMPT_VERSION}")


@pytest.mark.anyio
async def test_anymodel_sends_expected_payload_and_parses_reply():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("Authorization")
        seen["ua"] = request.headers.get("User-Agent")
        seen["body"] = json.loads(request.content)
        payload = json.dumps({"reply": "Тримайся, ти не наодинці. Що зараз найбільше тисне?", "crisis": False})
        return httpx.Response(200, json=_chat_completion(payload))

    engine = _make_engine(handler)
    req = _request(
        locale="uk",
        age_group="teen",
        messages=[
            Message(role="user", content="Перше повідомлення"),
            Message(role="user", content="Друге повідомлення поспіль"),
        ],
    )
    result = await engine.reply(req)

    assert result.reply == "Тримайся, ти не наодинці. Що зараз найбільше тисне?"
    assert result.crisis is False
    assert result.model == f"am/nemotron-3-ultra-550b-a55b/{PROMPT_VERSION}"
    assert seen["url"] == "https://anymodel.org/v1/chat/completions"
    assert seen["auth"] == f"Bearer {UPSTREAM_KEY}"
    assert seen["ua"] == "MoodFlow-Companion/1.0"
    assert seen["body"]["model"] == "am/nemotron-3-ultra-550b-a55b"
    assert seen["body"]["reasoning_effort"] == "none"
    assert seen["body"]["store"] is False
    assert seen["body"]["response_format"]["type"] == "json_schema"
    assert seen["body"]["messages"][0]["role"] == "system"
    assert "підліток" in seen["body"]["messages"][0]["content"]
    assert seen["body"]["messages"][1:] == [
        {"role": "user", "content": "Перше повідомлення"},
        {"role": "user", "content": "Друге повідомлення поспіль"},
    ]


@pytest.mark.anyio
async def test_anymodel_english_prompt_and_crisis_flag():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        payload = json.dumps({"reply": "I hear how heavy this feels right now. Support contacts are below.", "crisis": True})
        return httpx.Response(200, json=_chat_completion(payload))

    engine = _make_engine(handler)
    result = await engine.reply(_request(locale="en", age_group="adult", messages=[Message(role="user", content="Hard day")]))

    assert result.crisis is True
    assert "Reply ONLY in natural, supportive English" in seen["body"]["messages"][0]["content"]
    assert "User is an adult" in seen["body"]["messages"][0]["content"]


@pytest.mark.anyio
async def test_anymodel_strips_markdown_code_fence_and_formatting():
    fenced = '```json\n{"reply": "**Тримайся**!\\n# План\\n- Глибокий *вдих*\\n- Коротка `пауза`", "crisis": false}\n```'
    engine = _make_engine(lambda _: httpx.Response(200, json=_chat_completion(fenced)))

    result = await engine.reply(_request())
    assert result.reply == "Тримайся!\nПлан\nГлибокий вдих\nКоротка пауза"
    assert result.crisis is False


@pytest.mark.anyio
async def test_anymodel_clamps_reply_over_2000_chars():
    long_text = ("Це підтримка. " * 200).strip()
    assert len(long_text) > 2000
    payload = json.dumps({"reply": long_text, "crisis": False})
    engine = _make_engine(lambda _: httpx.Response(200, json=_chat_completion(payload)))

    result = await engine.reply(_request())
    assert 1 <= len(result.reply) <= 2000
    assert result.reply.endswith(".")


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(503, text="upstream down"),
        httpx.Response(429, text="rate limit"),
        httpx.Response(401, text="bad key"),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={"choices": []}),
        httpx.Response(200, json=_chat_completion("")),
        httpx.Response(200, json=_chat_completion("not json payload")),
        httpx.Response(200, json=_chat_completion('{"reply": "   ", "crisis": false}')),
        httpx.Response(200, json=_chat_completion('{"reply": "ok", "crisis": "maybe"}')),
    ],
)
def test_upstream_bad_responses_return_503(response):
    engine = _make_engine(lambda _: response)
    client = TestClient(create_app(Settings(COMPANION_API_KEY=COMPANION_KEY), engine), raise_server_exceptions=False)
    r = client.post(
        "/v1/reply",
        json={
            "request_id": str(uuid.uuid4()),
            "locale": "uk",
            "age_group": "adult",
            "messages": [{"role": "user", "content": "Привіт"}],
        },
        headers={"X-Companion-Key": COMPANION_KEY},
    )
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "model_unavailable"


@pytest.mark.parametrize("exc", [httpx.ReadTimeout("timed out"), httpx.ConnectError("refused")])
def test_upstream_network_errors_return_503_without_logging_user_text(exc, caplog):
    secret_user_text = "особистий секретний запис користувача"

    def handler(_: httpx.Request) -> httpx.Response:
        raise exc

    engine = _make_engine(handler)
    client = TestClient(create_app(Settings(COMPANION_API_KEY=COMPANION_KEY), engine), raise_server_exceptions=False)
    with caplog.at_level(logging.DEBUG):
        r = client.post(
            "/v1/reply",
            json={
                "request_id": str(uuid.uuid4()),
                "locale": "uk",
                "age_group": "adult",
                "messages": [{"role": "user", "content": secret_user_text}],
            },
            headers={"X-Companion-Key": COMPANION_KEY},
        )
    assert r.status_code == 503
    assert secret_user_text not in caplog.text
    assert UPSTREAM_KEY not in caplog.text


def test_health_with_anymodel_settings(monkeypatch):
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    app = create_app(
        Settings(
            COMPANION_API_KEY=COMPANION_KEY,
            COMPANION_ENGINE="anymodel",
            ANYMODEL_API_KEY=UPSTREAM_KEY,
        )
    )
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {
            "status": "ok",
            "engine": "anymodel",
            "model": f"am/nemotron-3-ultra-550b-a55b/{PROMPT_VERSION}",
        }


def test_unknown_request_fields_ignored():
    payload = json.dumps({"reply": "Окей, я поруч.", "crisis": False})
    engine = _make_engine(lambda _: httpx.Response(200, json=_chat_completion(payload)))
    client = TestClient(create_app(Settings(COMPANION_API_KEY=COMPANION_KEY), engine))
    r = client.post(
        "/v1/reply",
        json={
            "request_id": str(uuid.uuid4()),
            "locale": "uk",
            "age_group": "adult",
            "future_field": "ignored",
            "messages": [{"role": "user", "content": "Привіт", "extra": 1}],
        },
        headers={"X-Companion-Key": COMPANION_KEY},
    )
    assert r.status_code == 200
    assert r.json()["reply"] == "Окей, я поруч."

