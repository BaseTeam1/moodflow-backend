"""Per-client request limits for the auth endpoints that need no token (password guessing, mail spam).

Counts live in memory of this process. The backend runs a single uvicorn worker, so that is the whole
picture; with more workers or replicas each one counts on its own and the counters must move to a shared
store (Redis, Postgres). The client is the connection's address: behind the staging proxy uvicorn takes
it from X-Forwarded-For (see docker-compose.staging.yml).
"""
import math
import time
from collections import defaultdict, deque

from fastapi import Request, status

from app.core.config import settings
from app.core.errors import AppError

# Keys of clients that have gone quiet are dropped once there are this many.
_SWEEP_AT = 10_000


class RateLimiter:
    """Sliding window: at most `limit` requests per `window` seconds for each (scope, client)."""

    def __init__(self) -> None:
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._windows: dict[str, float] = {}

    def hit(self, scope: str, client: str, limit: int, window: float) -> float | None:
        """Count one request. Returns the seconds to wait if the limit is reached (not counted), else None."""
        now = time.monotonic()
        self._windows[scope] = window
        if len(self._hits) >= _SWEEP_AT:
            self._sweep(now)
        hits = self._hits[(scope, client)]
        while hits and hits[0] <= now - window:
            hits.popleft()
        if len(hits) >= limit:
            return hits[0] + window - now
        hits.append(now)
        return None

    def _sweep(self, now: float) -> None:
        stale = [key for key, hits in self._hits.items() if not hits or hits[-1] <= now - self._windows[key[0]]]
        for key in stale:
            del self._hits[key]

    def reset(self) -> None:
        self._hits.clear()


limiter = RateLimiter()


def rate_limit(scope: str, *, limit: int, window_seconds: int):
    """Route dependency: 429 `rate_limited` with Retry-After once a client goes over the limit."""

    async def dependency(request: Request) -> None:
        if not settings.RATE_LIMIT_ENABLED:
            return
        client = request.client.host if request.client else "unknown"
        retry_after = limiter.hit(scope, client, limit, window_seconds)
        if retry_after is not None:
            raise AppError(
                "Too many requests, try again later",
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                code="rate_limited",
                headers={"Retry-After": str(max(1, math.ceil(retry_after)))},
            )

    return dependency
