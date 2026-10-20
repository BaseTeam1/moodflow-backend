from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.security import create_access_token, hash_password, verify_password
from app.models.user import User
from app.schemas.auth import UserRegisterRequest, UserUpdateRequest, is_under_14, validate_parental_consent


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
    return create_access_token(data={"sub": str(user.id)})


async def update_profile(db: AsyncSession, user: User, payload: UserUpdateRequest) -> User:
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
