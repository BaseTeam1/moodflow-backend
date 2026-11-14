"""Reply engines. The ML specialist replaces StubEngine with the real model behind the same interface."""
from typing import Protocol

from companion.schemas import ReplyRequest, ReplyResponse


class EngineUnavailable(Exception):
    """The model/provider can't answer right now (maps to 503 model_unavailable)."""


class Engine(Protocol):
    name: str
    model: str

    async def reply(self, request: ReplyRequest) -> ReplyResponse: ...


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


def build_engine(name: str) -> Engine:
    if name == "stub":
        return StubEngine()
    raise ValueError(f"Unknown COMPANION_ENGINE: {name!r}")
