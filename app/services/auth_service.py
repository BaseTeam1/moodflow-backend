import logging
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import email
from app.core.errors import AppError
from app.core.security import create_access_token, hash_password, verify_password
from app.models.user import User
from app.models.verification_code import CodePurpose
from app.schemas.auth import (
    EmailChangeConfirm,
    EmailChangeRequest,
    PasswordResetConfirm,
    PasswordResetRequest,
    UserRegisterRequest,
    UserUpdateRequest,
    is_under_14,
    validate_parental_consent,
)
from app.services import verification_service

logger = logging.getLogger(__name__)


def _email_taken() -> AppError:
    return AppError("Email already registered", code="email_already_registered")


async def register_user(db: AsyncSession, payload: UserRegisterRequest) -> User:
    if await db.scalar(select(User).where(User.email == payload.email)):
        raise _email_taken()
    user = User(
        email=payload.email,
        hashed_password=hash_password(payload.password),
        first_name=payload.first_name,
        birth_date=payload.birth_date,
        parent_consent_confirmed=payload.parent_consent_confirmed,
        parent_email=payload.parent_email,
        is_active=True,
    )
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        # A concurrent registration with the same email won the race.
        await db.rollback()
        raise _email_taken() from None
    await db.refresh(user)
    return user


async def login(db: AsyncSession, email: str, password: str) -> str:
    """Return an access token for valid credentials."""
    user = await db.scalar(select(User).where(User.email == email.lower()))
    if not user or not verify_password(password, user.hashed_password):
        raise AppError(
            "Incorrect email or password",
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="invalid_credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise AppError("User account is inactive", status_code=status.HTTP_403_FORBIDDEN, code="account_inactive")
    return create_access_token(data={"sub": str(user.id), "ver": user.token_version})


async def update_profile(db: AsyncSession, user: User, payload: UserUpdateRequest) -> User:
    if "birth_date" in payload.model_fields_set:
        raise AppError(
            "Birth date cannot be changed after registration.",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="birth_date_readonly",
        )
    update_data = payload.model_dump(exclude_unset=True)
    # The age rule is checked against the profile as it will be after the update.
    merged = {
        "birth_date": user.birth_date,
        "parent_email": user.parent_email,
        "parent_consent_confirmed": user.parent_consent_confirmed,
    }
    merged.update({k: v for k, v in update_data.items() if k in merged})
    try:
        validate_parental_consent(**merged)
    except ValueError as e:
        raise AppError(str(e), status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, code="validation_error") from None
    if not is_under_14(merged["birth_date"]):
        update_data["parent_consent_confirmed"] = False
    for field, value in update_data.items():
        setattr(user, field, value)
    user.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(user)
    return user


async def deactivate_user(db: AsyncSession, user: User) -> None:
    user.is_active = False
    user.updated_at = datetime.now(UTC)
    await db.commit()


async def _send(to: str, subject: str, body: str, user: User) -> None:
    """Send after the commit; a mail failure is logged, never shown, so the answer can't reveal accounts."""
    try:
        await email.send_email(to, subject, body)
    except email.EmailSendError:
        logger.exception("Could not send %r to user %s", subject, user.id)


async def request_password_reset(db: AsyncSession, payload: PasswordResetRequest) -> None:
    """US-03. Answers the same for unknown, inactive and rate-limited emails."""
    email.ensure_available()
    user = await db.scalar(select(User).where(User.email == payload.email))
    if user is None or not user.is_active:
        return
    if await verification_service.sent_recently(db, user, CodePurpose.PASSWORD_RESET):
        return
    code = await verification_service.issue(db, user, CodePurpose.PASSWORD_RESET)
    await db.commit()
    await _send(
        user.email,
        "MoodFlow: код для скидання пароля",
        f"Твій код для скидання пароля: {code}\n\n"
        "Він діє 15 хвилин. Якщо ти не просив скинути пароль, просто проігноруй цей лист.",
        user,
    )


async def confirm_password_reset(db: AsyncSession, payload: PasswordResetConfirm) -> None:
    user = await db.scalar(select(User).where(User.email == payload.email))
    if user is None or not user.is_active:
        raise verification_service.invalid_code()
    await verification_service.consume(db, user, CodePurpose.PASSWORD_RESET, payload.code)
    user.hashed_password = hash_password(payload.new_password)
    user.token_version += 1  # log out every other session, including a possible intruder
    user.updated_at = datetime.now(UTC)
    await db.commit()


async def request_email_change(db: AsyncSession, user: User, payload: EmailChangeRequest) -> None:
    """US-05. The code goes to the NEW address, which proves the user owns it."""
    email.ensure_available()
    if not verify_password(payload.password, user.hashed_password):
        # Not 401: the client treats 401 as an expired session and logs the user out.
        raise AppError("Incorrect password", status_code=status.HTTP_400_BAD_REQUEST, code="invalid_password")
    if payload.new_email == user.email:
        raise AppError("This is already your email", status_code=status.HTTP_400_BAD_REQUEST, code="email_unchanged")
    if await db.scalar(select(User.id).where(User.email == payload.new_email)):
        raise _email_taken()
    if await verification_service.sent_recently(db, user, CodePurpose.EMAIL_CHANGE):
        raise AppError(
            "A code was sent less than a minute ago",
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            code="code_recently_sent",
        )
    code = await verification_service.issue(db, user, CodePurpose.EMAIL_CHANGE, new_email=payload.new_email)
    await db.commit()
    await _send(
        payload.new_email,
        "MoodFlow: підтвердження нової пошти",
        f"Код для підтвердження нової пошти: {code}\n\n"
        "Він діє 15 хвилин. Якщо ти не змінював пошту в MoodFlow, проігноруй цей лист.",
        user,
    )


async def confirm_email_change(db: AsyncSession, user: User, payload: EmailChangeConfirm) -> User:
    record = await verification_service.consume(db, user, CodePurpose.EMAIL_CHANGE, payload.code)
    old_email, new_email = user.email, record.new_email
    if await db.scalar(select(User.id).where(User.email == new_email, User.id != user.id)):
        await db.commit()  # the code is spent either way
        raise _email_taken()
    user.email = new_email
    user.updated_at = datetime.now(UTC)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise _email_taken() from None
    await db.refresh(user)
    # The old address learns about the change, in case it wasn't the owner who made it.
    await _send(
        old_email,
        "MoodFlow: пошту акаунта змінено",
        f"Пошту твого акаунта MoodFlow змінено на {new_email}.\n\n"
        "Якщо це був не ти, напиши в підтримку.",
        user,
    )
    return user
