import json
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from companion.engine import AnyModelEngine, EngineUnavailable, StubEngine
from companion.main import Settings, create_app
from companion.prompts import EXTRACT_PROMPT_VERSION
from companion.schemas import Message, ReplyRequest

KEY = "test-key-0123456789abcdef"


def _body(**overrides):
    body = {
        "request_id": str(uuid.uuid4()),
        "locale": "uk",
        "age_group": "adult",
        "messages": [{"role": "user", "content": "Сьогодні важкий день, спала 5 годин."}],
    }
    body.update(overrides)
    return body


def _request() -> ReplyRequest:
    return ReplyRequest(
        request_id=uuid.uuid4(),
        locale="uk",
        age_group="adult",
        messages=[Message(role="user", content="Іспит завтра, напружено, спала 5 годин.")],
    )


def _model_output(**overrides) -> dict:
    out = {
        "crisis": False,
        "has_mood": True,
        "score": 2,
        "stress_level": 4,
        "sleep_hours": 5,
        "tags": ["study", "sleep"],
        "note": "Завтра іспит, багато напруги, сну було мало.",
    }
    out.update(overrides)
    return out


def _engine_returning(output, seen=None) -> AnyModelEngine:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen["body"] = json.loads(request.content)
        content = output if isinstance(output, str) else json.dumps(output)
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": content}}]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False)
    return AnyModelEngine(api_key="sk-test", client=client)


def _client(engine=None) -> TestClient:
    return TestClient(create_app(Settings(COMPANION_API_KEY=KEY), engine), raise_server_exceptions=False)


def test_extract_stub_returns_neutral_draft():
    r = _client().post("/v1/extract", json=_body(), headers={"X-Companion-Key": KEY})
    assert r.status_code == 200
    assert r.json() == {
        "mood": {"score": 3, "stress_level": None, "sleep_hours": None, "tags": [], "note": None},
        "crisis": False,
        "model": "stub-0.1",
    }


def test_extract_requires_key():
    assert _client().post("/v1/extract", json=_body()).status_code == 401


def test_extract_validates_like_reply():
    body = _body(messages=[{"role": "assistant", "content": "Привіт"}])
    r = _client().post("/v1/extract", json=body, headers={"X-Companion-Key": KEY})
    assert r.status_code == 422


def test_extract_engine_unavailable_is_503():
    class Down(StubEngine):
        async def extract(self, request):
            raise EngineUnavailable

    r = _client(Down()).post("/v1/extract", json=_body(), headers={"X-Companion-Key": KEY})
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "model_unavailable"


@pytest.mark.anyio
async def test_anymodel_extract_parses_draft_and_sends_extract_prompt():
    seen = {}
    result = await _engine_returning(_model_output(), seen).extract(_request())

    assert result.crisis is False
    assert result.model == f"am/nemotron-3-ultra-550b-a55b/{EXTRACT_PROMPT_VERSION}"
    assert result.mood.score == 2
    assert result.mood.stress_level == 4
    assert result.mood.sleep_hours == 5
    assert result.mood.tags == ["study", "sleep"]
    assert result.mood.note == "Завтра іспит, багато напруги, сну було мало."
    assert seen["body"]["response_format"]["json_schema"]["name"] == "mood_draft"
    assert "ЧЕРНЕТКУ" in seen["body"]["messages"][0]["content"]
    assert seen["body"]["store"] is False


@pytest.mark.anyio
async def test_anymodel_extract_no_mood():
    out = _model_output(has_mood=False, score=None, stress_level=None, sleep_hours=None, tags=[], note=None)
    result = await _engine_returning(out).extract(_request())
    assert result.mood is None and result.crisis is False


@pytest.mark.anyio
async def test_anymodel_extract_crisis_never_gives_a_draft():
    result = await _engine_returning(_model_output(crisis=True)).extract(_request())
    assert result.crisis is True
    assert result.mood is None


@pytest.mark.anyio
async def test_anymodel_extract_drops_out_of_range_fields():
    out = _model_output(stress_level=9, sleep_hours=30, tags=["study", "party", "study"], note="  **Важко**  ")
    result = await _engine_returning(out).extract(_request())
    assert result.mood.stress_level is None
    assert result.mood.sleep_hours is None
    assert result.mood.tags == ["study"]
    assert result.mood.note == "Важко"


@pytest.mark.anyio
async def test_anymodel_extract_invalid_score_means_no_draft():
    result = await _engine_returning(_model_output(score=7)).extract(_request())
    assert result.mood is None


@pytest.mark.anyio
async def test_anymodel_extract_bad_json_is_unavailable():
    with pytest.raises(EngineUnavailable):
        await _engine_returning("not json").extract(_request())
