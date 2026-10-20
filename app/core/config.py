import base64
import binascii

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    DATABASE_URL: str
    JWT_SECRET_KEY: str
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    CORS_ORIGINS: list[str] = []
    # base64-encoded 32-byte key for AES-256-GCM (see app/core/crypto.py)
    ENCRYPTION_KEY: str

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
