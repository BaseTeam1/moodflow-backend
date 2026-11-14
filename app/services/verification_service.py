"""One-time 6-digit codes sent by email (password reset, email change).

A code lives 15 minutes, allows 5 wrong tries, and a new one can be sent once a minute. Only an
HMAC of the code (keyed with JWT_SECRET_KEY, bound to the user and the purpose) is stored, so a
database dump does not reveal live codes. A newer code replaces the older ones of the same purpose.
"""
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import AppError
from app.models.user import User
from app.models.verification_code import CodePurpose, VerificationCode

CODE_TTL = timedelta(minutes=15)
RESEND_INTERVAL = timedelta(seconds=60)
MAX_ATTEMPTS = 5


def invalid_code() -> AppError:
    # One answer for a wrong, expired, used or locked code, and for an unknown email.
    return AppError("The code is invalid or has expired", status_code=status.HTTP_400_BAD_REQUEST, code="invalid_code")


def _hash(user: User, purpose: CodePurpose, code: str) -> str:
    message = f"{purpose}:{user.id}:{code}".encode()
    return hmac.new(settings.JWT_SECRET_KEY.encode(), message, hashlib.sha256).hexdigest()


async def sent_recently(db: AsyncSession, user: User, purpose: CodePurpose) -> bool:
    since = datetime.now(UTC) - RESEND_INTERVAL
    stmt = select(VerificationCode.id).where(
        VerificationCode.user_id == user.id,
        VerificationCode.purpose == purpose,
        VerificationCode.created_at > since,
    )
    return await db.scalar(stmt.limit(1)) is not None


async def issue(db: AsyncSession, user: User, purpose: CodePurpose, *, new_email: str | None = None) -> str:
    """Store a new code (the caller commits) and return it in plain text for the email."""
    now = datetime.now(UTC)
    await db.execute(
        update(VerificationCode)
        .where(
            VerificationCode.user_id == user.id,
            VerificationCode.purpose == purpose,
            VerificationCode.used_at.is_(None),
        )
        .values(used_at=now)
    )
    code = f"{secrets.randbelow(1_000_000):06d}"
    db.add(
        VerificationCode(
            user_id=user.id,
            purpose=purpose,
            code_hash=_hash(user, purpose, code),
            new_email=new_email,
            expires_at=now + CODE_TTL,
            created_at=now,
        )
    )
    return code


async def consume(db: AsyncSession, user: User, purpose: CodePurpose, code: str) -> VerificationCode:
    """Mark the live code as used and return it (the caller commits), or raise `invalid_code`.

    A wrong guess is committed right away, so the attempt counter survives the error response.
    """
    now = datetime.now(UTC)
    record = await db.scalar(
        select(VerificationCode)
        .where(
            VerificationCode.user_id == user.id,
            VerificationCode.purpose == purpose,
            VerificationCode.used_at.is_(None),
            VerificationCode.expires_at > now,
        )
        .order_by(VerificationCode.created_at.desc())
        .limit(1)
        .with_for_update()
    )
    if record is None:
        raise invalid_code()
    if not hmac.compare_digest(record.code_hash, _hash(user, purpose, code)):
        record.attempts += 1
        if record.attempts >= MAX_ATTEMPTS:
            record.used_at = now
        await db.commit()
        raise invalid_code()
    record.used_at = now
    return record
