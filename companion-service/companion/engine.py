"""Reply engines for the MoodFlow AI companion service."""
import asyncio
import logging
import re
from typing import Protocol

import httpx
from pydantic import BaseModel, Field, ValidationError

from companion.prompts import (
    EXTRACT_JSON_SCHEMA,
    EXTRACT_PROMPT_VERSION,
    PROMPT_VERSION,
    RESPONSE_JSON_SCHEMA,
    TAG_CODES,
    build_extract_prompt,
    build_system_prompt,
)
from companion.schemas import ExtractResponse, MoodDraft, ReplyRequest, ReplyResponse

logger = logging.getLogger("companion")

DEFAULT_ANYMODEL_BASE_URL = "https://anymodel.org/v1"
DEFAULT_ANYMODEL_MODEL = "am/nemotron-3-ultra-550b-a55b"
MAX_MODEL_NAME_LEN = 100
MAX_REPLY_LEN = 2000

_CODE_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)
_UNDER_BOLD_RE = re.compile(r"__(.+?)__", re.DOTALL)
_ITALIC_RE = re.compile(r"(?<!\w)\*([^\s*](?:[^*]*?[^\s*])?)\*(?!\w)")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_BULLET_RE = re.compile(r"^\s{0,3}(?:[-*•]|\d+[.)])\s+", re.MULTILINE)
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")


class EngineUnavailable(Exception):
    """The model/provider can't answer right now (maps to 503 model_unavailable)."""


class Engine(Protocol):
    name: str
    model: str

    async def reply(self, request: ReplyRequest) -> ReplyResponse: ...

    async def extract(self, request: ReplyRequest) -> ExtractResponse: ...


_STUB_REPLIES = {
    "uk": (
        "Дякую, що розповідаєш про це. Схоже, це зараз для тебе важливо. "
        "Розкажи трохи більше: що ти відчуваєш, коли думаєш про це?"
    ),
    "en": (
        "Thank you for sharing that. It sounds like this matters to you right now. "
        "Could you tell me a bit more about how it makes you feel?"
    ),
}


class StubEngine:
    """Fixed supportive reply, never flags a crisis. For wiring and tests only."""

    name = "stub"
    model = "stub-0.1"

    async def reply(self, request: ReplyRequest) -> ReplyResponse:
        return ReplyResponse(reply=_STUB_REPLIES[request.locale], crisis=False, model=self.model)

    async def extract(self, request: ReplyRequest) -> ExtractResponse:
        """A neutral draft, so the confirm flow can be tried without a model."""
        return ExtractResponse(mood=MoodDraft(score=3), crisis=False, model=self.model)


class _ModelOutput(BaseModel):
    reply: str = Field(min_length=1)
    crisis: bool


class _ExtractOutput(BaseModel):
    crisis: bool
    has_mood: bool
    score: int | None = None
    stress_level: int | None = None
    sleep_hours: float | None = None
    tags: list[str] = Field(default_factory=list)
    note: str | None = None


def _in_range(value, low, high):
    return value if value is not None and low <= value <= high else None


def _to_draft(out: _ExtractOutput) -> MoodDraft | None:
    """Model output -> draft. Out-of-range optional fields are dropped; no valid score means no draft."""
    if out.crisis or not out.has_mood or _in_range(out.score, 1, 5) is None:
        return None
    tags = list(dict.fromkeys(t for t in out.tags if t in TAG_CODES))
    note = _sanitize_reply(out.note)[:500].strip() if out.note else ""
    return MoodDraft(
        score=out.score,
        stress_level=_in_range(out.stress_level, 1, 5),
        sleep_hours=_in_range(out.sleep_hours, 0, 24),
        tags=tags,
        note=note or None,
    )


def _format_model_version(model_id: str, prompt_version: str) -> str:
    suffix = f"/{prompt_version}"
    max_id_len = MAX_MODEL_NAME_LEN - len(suffix)
    if max_id_len <= 0:
        return prompt_version[:MAX_MODEL_NAME_LEN]
    return f"{model_id[:max_id_len]}{suffix}"


def _extract_content(data: object) -> str | None:
    if not isinstance(data, dict):
        return None
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    first = choices[0]
    if not isinstance(first, dict):
        return None
    message = first.get("message")
    if not isinstance(message, dict):
        return None
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [p.get("text", "") for p in content if isinstance(p, dict) and isinstance(p.get("text"), str)]
        return "".join(parts) if parts else None
    return None


def _sanitize_reply(text: str) -> str:
    cleaned = text.strip()
    cleaned = _BOLD_RE.sub(r"\1", cleaned)
    cleaned = _UNDER_BOLD_RE.sub(r"\1", cleaned)
    cleaned = _ITALIC_RE.sub(r"\1", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _HEADING_RE.sub("", cleaned)
    cleaned = _BULLET_RE.sub("", cleaned)
    cleaned = _MULTI_NEWLINE_RE.sub("\n\n", cleaned).strip()
    if len(cleaned) <= MAX_REPLY_LEN:
        return cleaned
    truncated = cleaned[:MAX_REPLY_LEN]
    for sep in (". ", "! ", "? ", "\n", " "):
        idx = truncated.rfind(sep)
        if idx >= MAX_REPLY_LEN // 2:
            end = idx + (1 if sep in (". ", "! ", "? ") else 0)
            return truncated[:end].rstrip()
    return truncated.rstrip()


class AnyModelEngine:
    """OpenAI-compatible LLM engine backed by AnyModel (am/nemotron-3-ultra-550b-a55b)."""

    name = "anymodel"

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = DEFAULT_ANYMODEL_BASE_URL,
        model_id: str = DEFAULT_ANYMODEL_MODEL,
        timeout_seconds: float = 18.0,
        reasoning_effort: str = "none",
        max_tokens: int = 400,
        temperature: float = 0.35,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("ANYMODEL_API_KEY must be set for the 'anymodel' engine.")
        if not model_id.strip():
            raise ValueError("ANYMODEL_MODEL must not be empty.")
        if timeout_seconds <= 0:
            raise ValueError("ANYMODEL_TIMEOUT_SECONDS must be positive.")

        self.api_key = api_key.strip()
        self.base_url = base_url.rstrip("/")
        self.model_id = model_id.strip()
        self.model = _format_model_version(self.model_id, PROMPT_VERSION)
        self.extract_model = _format_model_version(self.model_id, EXTRACT_PROMPT_VERSION)
        self.timeout_seconds = timeout_seconds
        self.reasoning_effort = reasoning_effort
        self.max_tokens = max_tokens
        self.temperature = temperature
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds),
            headers={"User-Agent": "MoodFlow-Companion/1.0"},
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _complete(self, request: ReplyRequest, system_prompt: str, response_format: dict) -> str:
        """One chat completion; returns the message content (code fence removed) or raises EngineUnavailable."""
        payload = {
            "model": self.model_id,
            "messages": [
                {"role": "system", "content": system_prompt},
                *[{"role": m.role, "content": m.content} for m in request.messages],
            ],
            "response_format": response_format,
            "reasoning_effort": self.reasoning_effort,
            "store": False,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "User-Agent": "MoodFlow-Companion/1.0",
        }
        url = f"{self.base_url}/chat/completions"

        try:
            resp = await asyncio.wait_for(
                self._client.post(url, json=payload, headers=headers),
                timeout=self.timeout_seconds,
            )
        except (TimeoutError, httpx.HTTPError) as exc:
            logger.warning("request %s: upstream transport error (%s)", request.request_id, type(exc).__name__)
            raise EngineUnavailable from None

        if resp.status_code != 200:
            logger.warning("request %s: upstream status %s", request.request_id, resp.status_code)
            raise EngineUnavailable

        try:
            raw_json = resp.json()
        except ValueError:
            logger.warning("request %s: upstream returned invalid JSON", request.request_id)
            raise EngineUnavailable from None

        content = _extract_content(raw_json)
        if not content:
            logger.warning("request %s: upstream returned empty content", request.request_id)
            raise EngineUnavailable

        fence_match = _CODE_FENCE_RE.match(content)
        return fence_match.group(1) if fence_match else content

    async def reply(self, request: ReplyRequest) -> ReplyResponse:
        system_prompt = build_system_prompt(request.locale, request.age_group)
        content = await self._complete(request, system_prompt, RESPONSE_JSON_SCHEMA)

        try:
            parsed = _ModelOutput.model_validate_json(content)
        except ValidationError:
            logger.warning("request %s: upstream content failed schema validation", request.request_id)
            raise EngineUnavailable from None

        cleaned_reply = _sanitize_reply(parsed.reply)
        if not cleaned_reply:
            logger.warning("request %s: sanitized reply was empty", request.request_id)
            raise EngineUnavailable

        return ReplyResponse(reply=cleaned_reply, crisis=parsed.crisis, model=self.model)

    async def extract(self, request: ReplyRequest) -> ExtractResponse:
        content = await self._complete(request, build_extract_prompt(request.locale), EXTRACT_JSON_SCHEMA)

        try:
            parsed = _ExtractOutput.model_validate_json(content)
        except ValidationError:
            logger.warning("request %s: extract content failed schema validation", request.request_id)
            raise EngineUnavailable from None

        return ExtractResponse(mood=_to_draft(parsed), crisis=parsed.crisis, model=self.extract_model)


def build_engine(
    name: str,
    *,
    api_key: str = "",
    base_url: str = DEFAULT_ANYMODEL_BASE_URL,
    model: str = DEFAULT_ANYMODEL_MODEL,
    timeout_seconds: float = 18.0,
    reasoning_effort: str = "none",
) -> Engine:
    if name == "stub":
        return StubEngine()
    if name == "anymodel":
        return AnyModelEngine(
            api_key=api_key,
            base_url=base_url,
            model_id=model,
            timeout_seconds=timeout_seconds,
            reasoning_effort=reasoning_effort,
        )
    raise ValueError(f"Unknown COMPANION_ENGINE: {name!r}")
