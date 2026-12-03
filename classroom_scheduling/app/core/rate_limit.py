import time
from collections import defaultdict, deque
from typing import Deque, Dict
from fastapi import Request
from fastapi.responses import JSONResponse, HTMLResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import settings


class AntiDoSMiddleware(BaseHTTPMiddleware):
    """
    In-memory sliding-window rate limiter + payload size guard + security headers.
    Protects login, account requests, and public endpoints against floods and DoS bursts.
    """

    def __init__(self, app):
        super().__init__(app)
        self.general_hits: Dict[str, Deque[float]] = defaultdict(deque)
        self.strict_hits: Dict[str, Deque[float]] = defaultdict(deque)

    def _get_client_ip(self, request: Request) -> str:
        forwarded = request.headers.get("X-Forwarded-For")
        if forwarded:
            return forwarded.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    def _is_rate_limited(self, store: Dict[str, Deque[float]], key: str, max_hits: int, window: int) -> bool:
        now = time.monotonic()
        timestamps = store[key]
        while timestamps and now - timestamps[0] > window:
            timestamps.popleft()
        if len(timestamps) >= max_hits:
            return True
        timestamps.append(now)
        return False

    async def dispatch(self, request: Request, call_next):
        # 1. Block oversized payloads immediately to prevent memory exhaustion DoS
        content_length = request.headers.get("content-length")
        if content_length and int(content_length) > settings.MAX_REQUEST_BODY_BYTES:
            return JSONResponse(status_code=413, content={"detail": "Payload too large."})

        client_ip = self._get_client_ip(request)
        path = request.url.path

        # Skip static assets from strict counting
        if not path.startswith("/static"):
            if self._is_rate_limited(
                self.general_hits,
                client_ip,
                settings.RATE_LIMIT_MAX_REQUESTS,
                settings.RATE_LIMIT_WINDOW_SECONDS,
            ):
                return HTMLResponse(
                    status_code=429,
                    content="<h1>429 Too Many Requests</h1><p>Rate limit exceeded. Please wait 60 seconds.</p>",
                )

            # Strict brute-force/spam protection on POST endpoints
            if request.method == "POST" and any(
                p in path for p in ("/login", "/request-account", "/reserve", "/profile-change")
            ):
                if self._is_rate_limited(
                    self.strict_hits,
                    f"{client_ip}:{path}",
                    settings.AUTH_RATE_LIMIT_MAX,
                    settings.RATE_LIMIT_WINDOW_SECONDS,
                ):
                    return HTMLResponse(
                        status_code=429,
                        content="<h1>429 Too Many Submissions</h1><p>Too many attempts. Try again in 1 minute.</p>",
                    )

        response = await call_next(request)

        # Security hardening headers
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        return response