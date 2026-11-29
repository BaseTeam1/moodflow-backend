"""US-01 Registration, US-02 Login, US-06 Logout (server side) and BR8 age rule."""
from datetime import UTC, datetime

import jwt
import pytest

from app.core.config import settings
from tests.conftest import API, auth_headers, login, register, years_ago

# --- US-01: registration -------------------------------------------------------------


async def test_register_creates_user(client):
    resp = await register(client, email="Ivan@Example.com")

    assert resp.status_code == 201
    body = resp.json()
    assert body["email"] == "ivan@example.com"  # stored lowercased
    assert body["first_name"] == "Іван"
    assert body["is_active"] is True
    assert body["parent_consent_confirmed"] is False
    assert "password" not in body and "hashed_password" not in body


async def test_register_duplicate_email_is_rejected_case_insensitively(client):
    assert (await register(client)).status_code == 201

    resp = await register(client, email="IVAN@example.com")

    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "email_already_registered"


@pytest.mark.parametrize(
    "password",
    [
        "abc12",  # shorter than 8
        "onlyletters",  # no digit
        "12345678",  # no letter
        "x" * 120 + "1234567890",  # longer than 128
    ],
)
async def test_register_rejects_weak_password(client, password):
    resp = await register(client, password=password)

    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"


async def test_validation_error_does_not_echo_password(client):
    resp = await register(client, password="onlyletters")

    assert "onlyletters" not in resp.text


@pytest.mark.parametrize("field", ["email", "password", "birth_date"])
async def test_register_requires_field(client, field):
    payload = {"email": "ivan@example.com", "password": "secret123", "birth_date": years_ago(20).isoformat()}
    del payload[field]

    resp = await client.post(f"{API}/auth/register", json=payload)

    assert resp.status_code == 422


async def test_register_rejects_invalid_email(client):
    resp = await register(client, email="not-an-email")

    assert resp.status_code == 422


async def test_password_is_stored_hashed(client):
    from sqlalchemy import select

    from app.models.user import User
    from tests.conftest import TestSession

    await register(client)
    async with TestSession() as session:
        user = await session.scalar(select(User).where(User.email == "ivan@example.com"))

    assert user.hashed_password != "secret123"
    assert user.hashed_password.startswith("$argon2id$")


# --- BUG-003 (BAS-106): birth date must be plausible, as in the mobile client ----------


@pytest.mark.parametrize("birth_date", ["2999-01-01", "1800-01-01"])
async def test_implausible_birth_date_is_rejected(client, birth_date):
    resp = await register(
        client, birth_date=birth_date, parent_email="parent@example.com", parent_consent_confirmed=True
    )

    assert resp.status_code == 422


# --- BR8: users under 14 need a parent's email and consent ---------------------------


async def test_under_14_without_parent_data_is_rejected(client):
    resp = await register(client, birth_date=years_ago(14, extra_days=1).isoformat())

    assert resp.status_code == 422


async def test_under_14_without_consent_is_rejected(client):
    resp = await register(
        client,
        birth_date=years_ago(10).isoformat(),
        parent_email="parent@example.com",
        parent_consent_confirmed=False,
    )

    assert resp.status_code == 422


async def test_under_14_with_parent_email_and_consent_is_registered(client):
    resp = await register(
        client,
        birth_date=years_ago(10).isoformat(),
        parent_email="Parent@Example.com",
        parent_consent_confirmed=True,
    )

    assert resp.status_code == 201
    body = resp.json()
    assert body["parent_email"] == "parent@example.com"
    assert body["parent_consent_confirmed"] is True


async def test_exactly_14_needs_no_parent_consent(client):
    resp = await register(client, birth_date=years_ago(14).isoformat())

    assert resp.status_code == 201


async def test_consent_flag_is_ignored_for_users_14_and_over(client):
    resp = await register(client, parent_consent_confirmed=True)

    assert resp.status_code == 201
    assert resp.json()["parent_consent_confirmed"] is False


@pytest.mark.parametrize("value", [years_ago(10).isoformat(), years_ago(30).isoformat(), None])
async def test_birth_date_is_read_only(client, value):
    headers = await auth_headers(client)
    before = (await client.get(f"{API}/auth/me", headers=headers)).json()["birth_date"]

    resp = await client.patch(f"{API}/auth/me", json={"birth_date": value}, headers=headers)

    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "birth_date_readonly"
    assert (await client.get(f"{API}/auth/me", headers=headers)).json()["birth_date"] == before


async def test_under_14_cannot_unlock_by_changing_birth_date(client):
    headers = await auth_headers(
        client,
        birth_date=years_ago(10).isoformat(),
        parent_email="parent@example.com",
        parent_consent_confirmed=True,
    )

    resp = await client.patch(f"{API}/auth/me", json={"birth_date": years_ago(20).isoformat()}, headers=headers)

    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "birth_date_readonly"


# --- US-02: login ---------------------------------------------------------------------


async def test_login_returns_bearer_token(client):
    await register(client)

    resp = await login(client, email="IVAN@example.com")

    assert resp.status_code == 200
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"]


async def test_token_lives_60_minutes(client):
    await register(client)
    token = (await login(client)).json()["access_token"]

    claims = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    minutes_left = (datetime.fromtimestamp(claims["exp"], UTC) - datetime.now(UTC)).total_seconds() / 60

    assert settings.ACCESS_TOKEN_EXPIRE_MINUTES == 60
    assert 59 <= minutes_left <= 60


@pytest.mark.parametrize(
    ("email", "password"),
    [("ivan@example.com", "wrong123"), ("nobody@example.com", "secret123")],
)
async def test_login_with_wrong_credentials_gives_same_error(client, email, password):
    await register(client)

    resp = await login(client, email=email, password=password)

    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_credentials"


async def test_me_returns_current_user(client):
    headers = await auth_headers(client)

    resp = await client.get(f"{API}/auth/me", headers=headers)

    assert resp.status_code == 200
    assert resp.json()["email"] == "ivan@example.com"
    assert resp.json()["first_name"] == "Іван"


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer not-a-jwt"}])
async def test_me_without_valid_token_is_unauthorized(client, headers):
    resp = await client.get(f"{API}/auth/me", headers=headers)

    assert resp.status_code == 401


async def test_expired_token_is_unauthorized(client):
    from datetime import timedelta

    from app.core.security import create_access_token

    headers = await auth_headers(client)
    me = (await client.get(f"{API}/auth/me", headers=headers)).json()
    expired = create_access_token({"sub": me["id"]}, expires_delta=timedelta(seconds=-1))

    resp = await client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {expired}"})

    assert resp.status_code == 401


# --- Deactivated account -------------------------------------------------------------


async def test_deactivated_account_cannot_log_in(client):
    headers = await auth_headers(client)
    assert (await client.delete(f"{API}/auth/me", headers=headers)).status_code == 204

    resp = await login(client)

    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "account_inactive"


async def test_deactivated_account_token_stops_working(client):
    headers = await auth_headers(client)
    await client.delete(f"{API}/auth/me", headers=headers)

    resp = await client.get(f"{API}/auth/me", headers=headers)

    assert resp.status_code == 401
