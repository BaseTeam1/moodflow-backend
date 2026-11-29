"""Per-client limits on the auth endpoints that need no token (password guessing, mail spam)."""
from app.core.config import settings
from app.core.rate_limit import RateLimiter
from tests.conftest import login, register


async def test_login_is_limited_per_client(client):
    assert (await register(client)).status_code == 201
    for _ in range(10):
        assert (await login(client, password="wrong-password1")).status_code == 401

    resp = await login(client)  # even the right password: the limit comes first

    assert resp.status_code == 429
    assert resp.json()["error"]["code"] == "rate_limited"
    assert 1 <= int(resp.headers["Retry-After"]) <= 60


async def test_limit_is_per_endpoint(client):
    for _ in range(10):
        await login(client, password="wrong-password1")

    resp = await register(client)

    assert resp.status_code == 201


async def test_limit_can_be_turned_off(client, monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", False)
    for _ in range(15):
        assert (await login(client, password="wrong-password1")).status_code == 401


def test_window_slides(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("app.core.rate_limit.time.monotonic", lambda: now[0])
    limiter = RateLimiter()

    assert limiter.hit("login", "1.2.3.4", 2, 60) is None
    now[0] += 30
    assert limiter.hit("login", "1.2.3.4", 2, 60) is None
    assert limiter.hit("login", "1.2.3.4", 2, 60) == 30  # refused, not counted
    assert limiter.hit("login", "5.6.7.8", 2, 60) is None  # another client
    now[0] += 30
    assert limiter.hit("login", "1.2.3.4", 2, 60) is None  # the first hit left the window
