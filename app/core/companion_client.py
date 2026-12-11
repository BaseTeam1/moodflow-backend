"""HTTP client for the companion model service (contract: docs/companion-api.md, v1).

Sends only conversation text, locale and age group: never names, emails or ids (the request_id is
random per call). Never log message text.
"""
import logging
import uuid
from dataclasses import dataclass
from typing import Literal

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.core.config import settings

logger = logging.getLogger(__name__)

Role = Literal["user", "assistant"]
AgeGroup = Literal["teen", "adult"]


class CompanionUnavailable(Exception):
    """Not configured, unreachable, timed out, or answered with something other than a valid 200."""


@dataclass(frozen=True)
class ChatTurn:
    role: Role
    content: str


class CompanionReply(BaseModel):
    reply: str = Field(min_length=1, max_length=2000)
    crisis: bool
    model: str = Field(min_length=1, max_length=100)


DraftTag = Literal["study", "work", "sleep", "social", "rest", "activity"]


class CompanionMood(BaseModel):
    score: int = Field(ge=1, le=5)
    stress_level: int | None = Field(default=None, ge=1, le=5)
    sleep_hours: float | None = Field(default=None, ge=0, le=24)
    tags: list[DraftTag] = Field(default_factory=list, max_length=6)
    note: str | None = Field(default=None, min_length=1, max_length=500)


class CompanionDraft(BaseModel):
    """`/v1/extract`: a mood entry read out of the conversation (BR3), or `mood: None`."""

    mood: CompanionMood | None
    crisis: bool
    model: str = Field(min_length=1, max_length=100)


def _http_client() -> httpx.AsyncClient:
    """Separate function so tests can swap in a mock transport."""
    return httpx.AsyncClient(base_url=settings.COMPANION_URL, timeout=settings.COMPANION_TIMEOUT_SECONDS)


def is_configured() -> bool:
    return bool(settings.COMPANION_URL)


async def get_reply(turns: list[ChatTurn], *, age_group: AgeGroup, locale: str = "uk") -> CompanionReply:
    return await _call("/v1/reply", CompanionReply, turns, age_group=age_group, locale=locale)


async def get_draft(turns: list[ChatTurn], *, age_group: AgeGroup, locale: str = "uk") -> CompanionDraft:
    return await _call("/v1/extract", CompanionDraft, turns, age_group=age_group, locale=locale)


async def _call[T: BaseModel](
    path: str, response_model: type[T], turns: list[ChatTurn], *, age_group: AgeGroup, locale: str
) -> T:
    if not is_configured():
        raise CompanionUnavailable("COMPANION_URL is not set")
    request_id = uuid.uuid4()
    body = {
        "request_id": str(request_id),
        "locale": locale,
        "age_group": age_group,
        "messages": [{"role": t.role, "content": t.content} for t in turns],
    }
    try:
        async with _http_client() as client:
            resp = await client.post(path, json=body, headers={"X-Companion-Key": settings.COMPANION_API_KEY})
    except httpx.HTTPError as exc:
        logger.warning("Companion request %s failed: %s", request_id, type(exc).__name__)
        raise CompanionUnavailable from None
    if resp.status_code != 200:
        # The error body is the service's own message; it never contains user text by contract.
        logger.warning("Companion request %s answered %s", request_id, resp.status_code)
        raise CompanionUnavailable
    try:
        return response_model.model_validate_json(resp.content)
    except ValidationError:
        logger.warning("Companion request %s returned an invalid body", request_id)
        raise CompanionUnavailable from None
