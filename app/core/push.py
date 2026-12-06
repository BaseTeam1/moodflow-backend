"""Push notifications. The backend is chosen by settings.PUSH_BACKEND (see app/core/config.py).

FCM HTTP v1 needs an OAuth access token. It is obtained from the service account JSON with a signed JWT
(PyJWT + cryptography, already dependencies), so no Google SDK is needed. A push carries only a fixed
text, never the user's data.
"""
import enum
import json
import logging
import time
from pathlib import Path

import httpx
import jwt

from app.core.config import settings

logger = logging.getLogger(__name__)

FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
FCM_SEND_URL = "https://fcm.googleapis.com/v1/projects/{project}/messages:send"
TIMEOUT_SECONDS = 10.0


class PushResult(enum.StrEnum):
    SENT = "sent"
    # The token no longer reaches an app install (uninstalled, expired): the caller deletes it.
    INVALID_TOKEN = "invalid_token"
    FAILED = "failed"


def is_enabled() -> bool:
    return settings.PUSH_BACKEND != "disabled"


class _AccessToken:
    """Cached OAuth access token for the service account."""

    def __init__(self) -> None:
        self._value = ""
        self._expires_at = 0.0

    def _assertion(self, account: dict) -> str:
        now = int(time.time())
        claims = {
            "iss": account["client_email"],
            "scope": FCM_SCOPE,
            "aud": account["token_uri"],
            "iat": now,
            "exp": now + 3600,
        }
        return jwt.encode(claims, account["private_key"], algorithm="RS256")

    async def get(self, client: httpx.AsyncClient) -> str:
        if self._value and time.time() < self._expires_at - 60:
            return self._value
        # A small local file, read about once an hour.
        account = json.loads(Path(settings.FCM_CREDENTIALS_FILE).read_text(encoding="utf-8"))
        resp = await client.post(
            account["token_uri"],
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": self._assertion(account),
            },
        )
        resp.raise_for_status()
        body = resp.json()
        self._value = body["access_token"]
        self._expires_at = time.time() + int(body.get("expires_in", 3600))
        return self._value


_access_token = _AccessToken()


def _is_invalid_token(resp: httpx.Response) -> bool:
    if resp.status_code == 404:
        return True
    if resp.status_code != 400:
        return False
    try:
        details = resp.json()["error"].get("details", [])
    except (ValueError, KeyError, AttributeError):
        return False
    for detail in details:
        if detail.get("errorCode") in ("UNREGISTERED", "INVALID_ARGUMENT"):
            return True
    return False


async def _send_fcm(token: str, title: str, body: str, data: dict[str, str]) -> PushResult:
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        try:
            access = await _access_token.get(client)
            resp = await client.post(
                FCM_SEND_URL.format(project=settings.FCM_PROJECT_ID),
                headers={"Authorization": f"Bearer {access}"},
                json={"message": {"token": token, "notification": {"title": title, "body": body}, "data": data}},
            )
        except (httpx.HTTPError, OSError, KeyError, ValueError):
            logger.exception("FCM request failed")
            return PushResult.FAILED
    if resp.status_code == 200:
        return PushResult.SENT
    if _is_invalid_token(resp):
        return PushResult.INVALID_TOKEN
    logger.error("FCM answered %s", resp.status_code)
    return PushResult.FAILED


async def send_push(token: str, title: str, body: str, data: dict[str, str] | None = None) -> PushResult:
    """Send one push to one device token. Never raises."""
    data = data or {}
    if settings.PUSH_BACKEND == "console":
        # The token is an install identifier, so only its end is logged.
        logger.info("Push to …%s: %s / %s %s", token[-6:], title, body, data)
        return PushResult.SENT
    if settings.PUSH_BACKEND == "fcm":
        return await _send_fcm(token, title, body, data)
    return PushResult.FAILED
