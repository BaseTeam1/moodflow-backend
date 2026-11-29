"""Shared fixtures for API tests.

Tests run against a real PostgreSQL database with migrations applied (as in CI).
Every test starts with empty user data, so the database name must end with "_test":
this guard stops the suite from wiping a development database by mistake.
"""
from datetime import date

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.core.database import get_db
from app.core.rate_limit import limiter
from app.main import app

API = "/api/v1"

_db_name = make_url(settings.DATABASE_URL).database or ""
if not _db_name.endswith("_test"):
    pytest.exit(
        f"Refusing to run tests against database '{_db_name}': its name must end with '_test'. "
        "Point DATABASE_URL at a test database (see README).",
        returncode=2,
    )

# NullPool: each test gets its own event loop, so connections must not be reused across loops.
engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
TestSession = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


async def _get_test_db():
    async with TestSession() as session:
        yield session


app.dependency_overrides[get_db] = _get_test_db


@pytest.fixture(autouse=True)
async def clean_db():
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM tags WHERE user_id IS NOT NULL"))
        await conn.execute(text("DELETE FROM users"))
    # Every test client has the same address, so the auth limits would carry over between tests.
    limiter.reset()
    yield


@pytest.fixture
def outbox(monkeypatch) -> list[dict]:
    """Turns mail on and records every message instead of sending it."""
    sent: list[dict] = []

    async def fake_send(to: str, subject: str, body: str) -> None:
        sent.append({"to": to, "subject": subject, "body": body})

    monkeypatch.setattr(settings, "EMAIL_BACKEND", "smtp")
    monkeypatch.setattr("app.core.email.send_email", fake_send)
    return sent


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def years_ago(years: int, extra_days: int = 0) -> date:
    """Birth date for someone who is exactly `years` old today (minus `extra_days`)."""
    today = date.today()
    try:
        d = today.replace(year=today.year - years)
    except ValueError:  # 29 February
        d = today.replace(year=today.year - years, day=28)
    return date.fromordinal(d.toordinal() + extra_days)


def user_payload(**overrides) -> dict:
    payload = {
        "first_name": "Іван",
        "email": "ivan@example.com",
        "password": "secret123",
        "birth_date": years_ago(20).isoformat(),
    }
    payload.update(overrides)
    return payload


async def register(client: AsyncClient, **overrides):
    return await client.post(f"{API}/auth/register", json=user_payload(**overrides))


async def login(client: AsyncClient, email: str = "ivan@example.com", password: str = "secret123"):
    return await client.post(f"{API}/auth/login", data={"username": email, "password": password})


async def auth_headers(client: AsyncClient, **overrides) -> dict:
    payload = user_payload(**overrides)
    assert (await register(client, **overrides)).status_code == 201
    resp = await login(client, payload["email"], payload["password"])
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}
