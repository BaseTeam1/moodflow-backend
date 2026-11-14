"""US-03 password reset and US-05 confirmed email change, both with 6-digit emailed codes."""
import re

import pytest
from sqlalchemy import text

from app.core.config import settings
from tests.conftest import API, auth_headers, engine, login, register

RESET = f"{API}/auth/password-reset"
EMAIL_CHANGE = f"{API}/auth/me/email-change"


def code_in(message: dict) -> str:
    match = re.search(r"\b(\d{6})\b", message["body"])
    assert match, message["body"]
    return match.group(1)


async def run_sql(sql: str, **params):
    async with engine.begin() as conn:
        return await conn.execute(text(sql), params)


async def request_reset(client, email="ivan@example.com"):
    return await client.post(f"{RESET}/request", json={"email": email})


async def confirm_reset(client, code, email="ivan@example.com", new_password="newpass456"):
    return await client.post(f"{RESET}/confirm", json={"email": email, "code": code, "new_password": new_password})


@pytest.fixture
async def user(client):
    assert (await register(client)).status_code == 201


@pytest.fixture
async def headers(client):
    return await auth_headers(client)


# --- US-03: password reset ------------------------------------------------------------


async def test_reset_code_is_emailed(client, user, outbox):
    resp = await request_reset(client, "IVAN@example.com")

    assert resp.status_code == 204
    assert [m["to"] for m in outbox] == ["ivan@example.com"]
    assert len(code_in(outbox[0])) == 6


async def test_reset_answers_the_same_for_unknown_email(client, user, outbox):
    resp = await request_reset(client, "nobody@example.com")

    assert resp.status_code == 204
    assert outbox == []


async def test_reset_is_not_sent_to_deactivated_account(client, headers, outbox):
    assert (await client.delete(f"{API}/auth/me", headers=headers)).status_code == 204

    assert (await request_reset(client)).status_code == 204
    assert outbox == []


async def test_reset_without_mail_setup_is_unavailable(client, user, monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_BACKEND", "disabled")

    resp = await request_reset(client)

    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "email_unavailable"


async def test_reset_code_sets_new_password(client, user, outbox):
    await request_reset(client)

    assert (await confirm_reset(client, code_in(outbox[0]))).status_code == 204

    assert (await login(client, password="newpass456")).status_code == 200
    assert (await login(client, password="secret123")).status_code == 401


async def test_reset_revokes_tokens_issued_before(client, headers, outbox):
    assert (await client.get(f"{API}/auth/me", headers=headers)).status_code == 200
    await request_reset(client)
    assert (await confirm_reset(client, code_in(outbox[0]))).status_code == 204

    assert (await client.get(f"{API}/auth/me", headers=headers)).status_code == 401

    resp = await login(client, password="newpass456")
    fresh = {"Authorization": f"Bearer {resp.json()['access_token']}"}
    assert (await client.get(f"{API}/auth/me", headers=fresh)).status_code == 200


async def test_email_change_keeps_tokens_valid(client, headers, outbox):
    resp = await client.post(EMAIL_CHANGE, headers=headers, json={"new_email": "new@example.com", "password": "secret123"})
    assert resp.status_code == 204
    resp = await client.post(f"{EMAIL_CHANGE}/confirm", headers=headers, json={"code": code_in(outbox[0])})
    assert resp.status_code == 200

    assert (await client.get(f"{API}/auth/me", headers=headers)).status_code == 200


async def test_reset_code_works_once(client, user, outbox):
    await request_reset(client)
    code = code_in(outbox[0])
    assert (await confirm_reset(client, code)).status_code == 204

    resp = await confirm_reset(client, code, new_password="third789")

    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_code"


async def test_wrong_code_is_rejected(client, user, outbox):
    await request_reset(client)
    wrong = "000000" if code_in(outbox[0]) != "000000" else "111111"

    resp = await confirm_reset(client, wrong)

    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_code"
    assert (await login(client)).status_code == 200


async def test_code_locks_after_five_wrong_tries(client, user, outbox):
    await request_reset(client)
    code = code_in(outbox[0])
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert (await confirm_reset(client, wrong)).status_code == 400

    assert (await confirm_reset(client, code)).status_code == 400


async def test_expired_code_is_rejected(client, user, outbox):
    await request_reset(client)
    await run_sql("UPDATE verification_codes SET expires_at = now() - interval '1 second'")

    assert (await confirm_reset(client, code_in(outbox[0]))).status_code == 400


async def test_new_code_waits_a_minute_and_replaces_the_old_one(client, user, outbox):
    await request_reset(client)
    await request_reset(client)
    assert len(outbox) == 1

    await run_sql("UPDATE verification_codes SET created_at = now() - interval '2 minutes'")
    await request_reset(client)
    assert len(outbox) == 2
    old, new = code_in(outbox[0]), code_in(outbox[1])

    if old != new:
        assert (await confirm_reset(client, old)).status_code == 400
    assert (await confirm_reset(client, new)).status_code == 204


async def test_code_is_not_stored_in_plain_text(client, user, outbox):
    await request_reset(client)
    code = code_in(outbox[0])

    stored = (await run_sql("SELECT code_hash FROM verification_codes")).scalar()

    assert code not in stored


async def test_reset_for_unknown_email_gives_the_same_error(client, user):
    resp = await confirm_reset(client, "123456", email="nobody@example.com")
    assert resp.json()["error"]["code"] == "invalid_code"


@pytest.mark.parametrize(
    "body",
    [
        {"email": "ivan@example.com", "code": "123456", "new_password": "onlyletters"},
        {"email": "ivan@example.com", "code": "12345", "new_password": "newpass456"},
        {"email": "ivan@example.com", "code": "abcdef", "new_password": "newpass456"},
    ],
)
async def test_reset_confirm_is_validated(client, user, body):
    assert (await client.post(f"{RESET}/confirm", json=body)).status_code == 422


# --- US-05: email change with confirmation -------------------------------------------


async def start_change(client, headers, new_email="new@example.com", password="secret123"):
    return await client.post(EMAIL_CHANGE, json={"new_email": new_email, "password": password}, headers=headers)


async def test_email_changes_only_after_code_from_new_address(client, headers, outbox):
    assert (await start_change(client, headers, "New@Example.com")).status_code == 204
    assert [m["to"] for m in outbox] == ["new@example.com"]
    me = await client.get(f"{API}/auth/me", headers=headers)
    assert me.json()["email"] == "ivan@example.com"

    resp = await client.post(f"{EMAIL_CHANGE}/confirm", json={"code": code_in(outbox[0])}, headers=headers)

    assert resp.status_code == 200
    assert resp.json()["email"] == "new@example.com"
    assert outbox[1]["to"] == "ivan@example.com"
    assert "new@example.com" in outbox[1]["body"]
    assert (await login(client, email="new@example.com")).status_code == 200
    assert (await login(client, email="ivan@example.com")).status_code == 401


async def test_email_change_needs_the_password(client, headers, outbox):
    resp = await start_change(client, headers, password="wrong123")

    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_password"
    assert outbox == []


async def test_email_change_rejects_same_address(client, headers, outbox):
    resp = await start_change(client, headers, "IVAN@example.com")
    assert resp.json()["error"]["code"] == "email_unchanged"


async def test_email_change_rejects_taken_address(client, headers, outbox):
    assert (await register(client, email="taken@example.com")).status_code == 201

    resp = await start_change(client, headers, "taken@example.com")

    assert resp.json()["error"]["code"] == "email_already_registered"
    assert outbox == []


async def test_address_taken_before_confirmation_is_rejected(client, headers, outbox):
    await start_change(client, headers)
    assert (await register(client, email="new@example.com")).status_code == 201

    resp = await client.post(f"{EMAIL_CHANGE}/confirm", json={"code": code_in(outbox[0])}, headers=headers)

    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "email_already_registered"


async def test_email_change_wrong_code_keeps_email(client, headers, outbox):
    await start_change(client, headers)
    wrong = "000000" if code_in(outbox[0]) != "000000" else "111111"

    resp = await client.post(f"{EMAIL_CHANGE}/confirm", json={"code": wrong}, headers=headers)

    assert resp.json()["error"]["code"] == "invalid_code"
    assert (await client.get(f"{API}/auth/me", headers=headers)).json()["email"] == "ivan@example.com"


async def test_email_change_code_can_be_resent_after_a_minute(client, headers, outbox):
    await start_change(client, headers)

    resp = await start_change(client, headers)

    assert resp.status_code == 429
    assert resp.json()["error"]["code"] == "code_recently_sent"


async def test_reset_code_does_not_change_email(client, headers, outbox):
    """Codes are bound to their purpose."""
    await request_reset(client)

    resp = await client.post(f"{EMAIL_CHANGE}/confirm", json={"code": code_in(outbox[0])}, headers=headers)

    assert resp.status_code == 400


async def test_email_change_requires_login(client):
    resp = await client.post(EMAIL_CHANGE, json={"new_email": "a@example.com", "password": "x"})
    assert resp.status_code == 401
