import base64
import binascii
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    DATABASE_URL: str
    JWT_SECRET_KEY: str
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    CORS_ORIGINS: list[str] = []
    # base64-encoded 32-byte key for AES-256-GCM (see app/core/crypto.py)
    ENCRYPTION_KEY: str
    # Outgoing mail (password reset and email change codes, see app/core/email.py).
    # "disabled": the endpoints that send mail answer 503; "console": the message is logged (local dev only,
    # it contains the code); "smtp": sent through the server below.
    EMAIL_BACKEND: Literal["disabled", "console", "smtp"] = "disabled"
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_STARTTLS: bool = True
    EMAIL_FROM: str = "MoodFlow <no-reply@moodflow.app>"
    # AI companion model service (companion-service/, docs/companion-api.md). Empty URL: the companion
    # endpoints that need the model answer 503 companion_unavailable.
    COMPANION_URL: str = ""
    COMPANION_API_KEY: str = ""
    COMPANION_TIMEOUT_SECONDS: float = 20.0
    # User messages per UTC day (crisis messages are never blocked) and messages sent to the model per call.
    COMPANION_DAILY_LIMIT: int = 50
    COMPANION_HISTORY_LIMIT: int = Field(default=20, ge=1, le=20)
    # Per-client limits on login, registration and the emailed-code endpoints (app/core/rate_limit.py).
    RATE_LIMIT_ENABLED: bool = True

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @field_validator("ENCRYPTION_KEY")
    @classmethod
    def validate_encryption_key(cls, v: str) -> str:
        try:
            key = base64.b64decode(v, validate=True)
        except binascii.Error:
            raise ValueError("ENCRYPTION_KEY must be valid base64.") from None
        if len(key) != 32:
            raise ValueError("ENCRYPTION_KEY must decode to exactly 32 bytes (AES-256).")
        return v


settings = Settings()
