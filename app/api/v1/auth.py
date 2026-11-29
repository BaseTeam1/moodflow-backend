from fastapi import APIRouter, Depends, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user
from app.core.database import get_db
from app.core.rate_limit import rate_limit
from app.models.user import User
from app.schemas.auth import (
    EmailChangeConfirm,
    EmailChangeRequest,
    PasswordResetConfirm,
    PasswordResetRequest,
    TokenResponse,
    UserRegisterRequest,
    UserResponse,
    UserUpdateRequest,
)
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post(
    "/register",
    dependencies=[Depends(rate_limit("register", limit=10, window_seconds=3600))],
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user"
)
async def register(payload: UserRegisterRequest, db: AsyncSession = Depends(get_db)):
    return await auth_service.register_user(db, payload)


@router.post(
    "/login",
    dependencies=[Depends(rate_limit("login", limit=10, window_seconds=60))],
    response_model=TokenResponse,
    summary="Authenticate a user and return a JWT token"
)
async def login(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: AsyncSession = Depends(get_db)
):
    access_token = await auth_service.login(db, form_data.username, form_data.password)
    return TokenResponse(access_token=access_token)


@router.get(
    "/me",
    response_model=UserResponse,
    summary="Get the current authenticated user's information"
)
async def read_current_user(current_user: User = Depends(get_current_user)):
    return current_user


@router.patch(
    "/me",
    response_model=UserResponse,
    summary="Update the current authenticated user's information"
)
async def update_profile(
    payload: UserUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await auth_service.update_profile(db, current_user, payload)


@router.delete(
    "/me",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Deactivate the current authenticated user's account"
)
async def deactivate_account(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    await auth_service.deactivate_user(db, current_user)


@router.post(
    "/password-reset/request",
    dependencies=[Depends(rate_limit("password_reset_request", limit=5, window_seconds=600))],
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Email a 6-digit password reset code (same answer whether or not the email is registered)"
)
async def request_password_reset(payload: PasswordResetRequest, db: AsyncSession = Depends(get_db)):
    await auth_service.request_password_reset(db, payload)


@router.post(
    "/password-reset/confirm",
    dependencies=[Depends(rate_limit("password_reset_confirm", limit=10, window_seconds=600))],
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Set a new password with the emailed code"
)
async def confirm_password_reset(payload: PasswordResetConfirm, db: AsyncSession = Depends(get_db)):
    await auth_service.confirm_password_reset(db, payload)


@router.post(
    "/me/email-change",
    dependencies=[Depends(rate_limit("email_change_request", limit=5, window_seconds=600))],
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Start an email change: checks the password and emails a code to the new address"
)
async def request_email_change(
    payload: EmailChangeRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    await auth_service.request_email_change(db, current_user, payload)


@router.post(
    "/me/email-change/confirm",
    dependencies=[Depends(rate_limit("email_change_confirm", limit=10, window_seconds=600))],
    response_model=UserResponse,
    summary="Finish an email change with the code sent to the new address"
)
async def confirm_email_change(
    payload: EmailChangeConfirm,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await auth_service.confirm_email_change(db, current_user, payload)
