"""MoodFlow companion ML service: implements docs/companion-api.md (v1).

Stateless. Never log message text: only request ids, timings and errors.
"""
import hmac
import logging
import time
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from companion.engine import (
    DEFAULT_ANYMODEL_BASE_URL,
    DEFAULT_ANYMODEL_MODEL,
    Engine,
    EngineUnavailable,
    build_engine,
)
from companion.schemas import ExtractResponse, ReplyRequest, ReplyResponse

logger = logging.getLogger("companion")


class Settings(BaseSettings):
    COMPANION_API_KEY: str = Field(min_length=16)
    COMPANION_ENGINE: str = "stub"
    ANYMODEL_API_KEY: str = ""
    ANYMODEL_BASE_URL: str = DEFAULT_ANYMODEL_BASE_URL
    ANYMODEL_MODEL: str = DEFAULT_ANYMODEL_MODEL
    ANYMODEL_TIMEOUT_SECONDS: float = Field(default=18.0, gt=0)
    ANYMODEL_REASONING_EFFORT: Literal["none", "low", "medium", "high"] = "none"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


class ServiceError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        self.status_code, self.code, self.message = status_code, code, message


def _error(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"error": {"code": code, "message": message}})


def create_app(settings: Settings | None = None, engine: Engine | None = None) -> FastAPI:
    settings = settings or Settings()
    engine = engine or build_engine(
        settings.COMPANION_ENGINE,
        api_key=settings.ANYMODEL_API_KEY,
        base_url=settings.ANYMODEL_BASE_URL,
        model=settings.ANYMODEL_MODEL,
        timeout_seconds=settings.ANYMODEL_TIMEOUT_SECONDS,
        reasoning_effort=settings.ANYMODEL_REASONING_EFFORT,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            yield
        finally:
            aclose = getattr(engine, "aclose", None)
            if callable(aclose):
                await aclose()

    app = FastAPI(title="MoodFlow Companion", version="1", lifespan=lifespan)

    @app.exception_handler(ServiceError)
    async def _service_error(_: Request, exc: ServiceError):
        return _error(exc.status_code, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError):
        # Only field locations, never the submitted input (it contains the user's words).
        fields = sorted({".".join(str(p) for p in e["loc"]) for e in exc.errors()})
        return _error(422, "validation_error", "Invalid request: " + ", ".join(fields))

    @app.exception_handler(Exception)
    async def _internal_error(_: Request, exc: Exception):
        logger.exception("Unhandled error")
        return _error(500, "internal_error", "Internal error.")

    def require_key(x_companion_key: str | None = Header(default=None)) -> None:
        if not x_companion_key or not hmac.compare_digest(x_companion_key, settings.COMPANION_API_KEY):
            raise ServiceError(401, "unauthorized", "Missing or invalid X-Companion-Key.")

    @app.get("/health")
    async def health():
        return {"status": "ok", "engine": engine.name, "model": engine.model}

    @app.post("/v1/reply", response_model=ReplyResponse, dependencies=[Depends(require_key)])
    async def reply(body: ReplyRequest) -> ReplyResponse:
        started = time.perf_counter()
        try:
            result = await engine.reply(body)
        except EngineUnavailable:
            logger.warning("request %s: model unavailable", body.request_id)
            raise ServiceError(503, "model_unavailable", "The model is unavailable.") from None
        logger.info("request %s: %.0f ms, crisis=%s", body.request_id, (time.perf_counter() - started) * 1000,
                    result.crisis)
        return result

    @app.post("/v1/extract", response_model=ExtractResponse, dependencies=[Depends(require_key)])
    async def extract(body: ReplyRequest) -> ExtractResponse:
        """A mood-entry draft from the conversation (BR3). Same request as /v1/reply."""
        started = time.perf_counter()
        try:
            result = await engine.extract(body)
        except EngineUnavailable:
            logger.warning("request %s: model unavailable (extract)", body.request_id)
            raise ServiceError(503, "model_unavailable", "The model is unavailable.") from None
        logger.info("request %s: extract %.0f ms, mood=%s, crisis=%s", body.request_id,
                    (time.perf_counter() - started) * 1000, result.mood is not None, result.crisis)
        return result

    return app
