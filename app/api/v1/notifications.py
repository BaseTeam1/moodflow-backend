import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.notification import DeviceRegisterRequest, DeviceResponse, ReminderSettings
from app.services import notification_service

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get(
    "/settings",
    response_model=ReminderSettings,
    summary="Daily reminder settings (off at 20:00 Europe/Kyiv until changed)"
)
async def get_settings(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await notification_service.get_settings(db, current_user)


@router.put(
    "/settings",
    response_model=ReminderSettings,
    summary="Turn the daily reminder on or off and set its time (at most one push a day, BR5)"
)
async def update_settings(
    payload: ReminderSettings,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await notification_service.update_settings(db, current_user, payload)


@router.post(
    "/devices",
    response_model=DeviceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register this app install's FCM token (idempotent; call after login and on token refresh)"
)
async def register_device(
    payload: DeviceRegisterRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    return await notification_service.register_device(db, current_user, payload)


@router.delete(
    "/devices/{device_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Forget a device (call before logout)"
)
async def unregister_device(
    device_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    await notification_service.unregister_device(db, current_user, device_id)
