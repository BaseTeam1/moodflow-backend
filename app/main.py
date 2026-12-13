import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Response, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.account import router as account_router
from app.api.v1.ai import router as ai_router
from app.api.v1.analytics import router as analytics_router
from app.api.v1.auth import router as auth_router
from app.api.v1.comments import router as comments_router
from app.api.v1.moods import router as moods_router
from app.api.v1.notifications import router as notifications_router
from app.api.v1.tags import router as tags_router
from app.core.config import settings
from app.core.database import get_db
from app.core.errors import register_error_handlers
from app.schemas.common import ERROR_RESPONSES
from app.services import reminder_service

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Daily reminders (stage 7): one background task per process, off unless REMINDER_SCHEDULER_ENABLED.
    task = asyncio.create_task(reminder_service.reminder_loop()) if settings.REMINDER_SCHEDULER_ENABLED else None
    yield
    if task is not None:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="MoodFlow API", version="1.0.1", lifespan=lifespan)
register_error_handlers(app)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(auth_router, prefix="/api/v1", responses=ERROR_RESPONSES)
app.include_router(account_router, prefix="/api/v1", responses=ERROR_RESPONSES)
app.include_router(tags_router, prefix="/api/v1", responses=ERROR_RESPONSES)
app.include_router(moods_router, prefix="/api/v1", responses=ERROR_RESPONSES)
app.include_router(comments_router, prefix="/api/v1", responses=ERROR_RESPONSES)
app.include_router(ai_router, prefix="/api/v1", responses=ERROR_RESPONSES)
app.include_router(analytics_router, prefix="/api/v1", responses=ERROR_RESPONSES)
app.include_router(notifications_router, prefix="/api/v1", responses=ERROR_RESPONSES)


@app.get("/health", tags = ["Health"])
async def health_check(response: Response, db: AsyncSession = Depends(get_db)):
    try:
        result = await db.execute(text("SELECT 1"))
    except Exception:
        # The endpoint is public: the reason goes to the log, not to whoever asks.
        logger.exception("Health check: database is unreachable")
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "unhealthy", "db_connected": False}
    return {"status": "ok", "db_connected": result.scalar() == 1}


