import uuid

import pytest
from fastapi.testclient import TestClient

from companion.engine import EngineUnavailable, StubEngine
from companion.main import Settings, create_app

KEY = "test-key-0123456789abcdef"


def _client(engine=None) -> TestClient:
    return TestClient(create_app(Settings(COMPANION_API_KEY=KEY), engine), raise_server_exceptions=False)


def _body(**overrides):
    body = {
        "request_id": str(uuid.uuid4()),
        "locale": "uk",
        "age_group": "adult",
        "messages": [{"role": "user", "content": "Сьогодні важкий день."}],
    }
    body.update(overrides)
    return body


def test_health():
    r = _client().get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "engine": "stub", "model": "stub-0.1"}


def test_reply_ok():
    r = _client().post("/v1/reply", json=_body(), headers={"X-Companion-Key": KEY})
    assert r.status_code == 200
    data = r.json()
    assert data["reply"] and data["crisis"] is False and data["model"] == "stub-0.1"


@pytest.mark.parametrize("headers", [{}, {"X-Companion-Key": "wrong"}])
def test_reply_requires_key(headers):
    r = _client().post("/v1/reply", json=_body(), headers=headers)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "unauthorized"


@pytest.mark.parametrize(
    "overrides",
    [
        {"messages": []},
        {"messages": [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]},
        {"messages": [{"role": "user", "content": "a"}] * 21},
        {"messages": [{"role": "system", "content": "a"}]},
        {"age_group": "child"},
    ],
)
def test_reply_validation(overrides):
    r = _client().post("/v1/reply", json=_body(**overrides), headers={"X-Companion-Key": KEY})
    assert r.status_code == 422
    error = r.json()["error"]
    assert error["code"] == "validation_error"


def test_validation_error_does_not_echo_text():
    secret = "дуже особистий текст"
    body = _body(messages=[{"role": "assistant", "content": secret}])
    r = _client().post("/v1/reply", json=body, headers={"X-Companion-Key": KEY})
    assert r.status_code == 422
    assert secret not in r.text


def test_engine_unavailable_is_503():
    class Down(StubEngine):
        async def reply(self, request):
            raise EngineUnavailable

    r = _client(Down()).post("/v1/reply", json=_body(), headers={"X-Companion-Key": KEY})
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "model_unavailable"
