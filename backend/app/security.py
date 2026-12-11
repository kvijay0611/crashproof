from __future__ import annotations

import os
import re
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

_SECRET = re.compile(r"sk-[A-Za-z0-9_\-]{8,}")

SECURITY_HEADERS: tuple[tuple[str, str], ...] = (
    (
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
        "base-uri 'self'; form-action 'self'; object-src 'none'",
    ),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
    ("X-Permitted-Cross-Domain-Policies", "none"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
)

_MAX_BODY = 16_384


def redact(text: str, *, limit: int | None = 300) -> str:
    cleaned = text or ""
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if key:
        cleaned = cleaned.replace(key, "[redacted]")
    cleaned = _SECRET.sub("[redacted]", cleaned)
    if limit is not None:
        return cleaned[:limit]
    return cleaned


class RateLimiter:
    def __init__(self, limit: int, window_seconds: float) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            bucket = self._hits[key]
            while bucket and now - bucket[0] > self.window_seconds:
                bucket.popleft()
            if len(bucket) >= self.limit:
                raise HTTPException(status_code=429, detail="Rate limit exceeded. Try again shortly.")
            bucket.append(now)


def client_key(request: Request) -> str:
    if request.client is None or not request.client.host:
        return "unknown"
    return request.client.host


def enforce_rate_limit(request: Request) -> None:
    limiter: RateLimiter = request.app.state.limiter
    limiter.check(client_key(request))


class SecurityHeadersMiddleware:
    """Add security headers and refuse oversized API bodies without buffering streams."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path") or ""
        method = scope.get("method", "GET").upper()
        incoming = receive

        if path.startswith("/api") and method in {"POST", "PUT", "PATCH"}:
            buffered: list[dict] = []
            total = 0
            while True:
                message = await receive()
                buffered.append(message)
                if message["type"] != "http.request":
                    break
                total += len(message.get("body", b""))
                if total > _MAX_BODY:
                    await self._reject(send, path)
                    return
                if not message.get("more_body", False):
                    break
            queue = buffered

            async def incoming() -> dict:
                if queue:
                    return queue.pop(0)
                return await receive()

        async def send_wrapper(message: dict) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                present = {name.lower() for name, _ in headers}
                for name, value in SECURITY_HEADERS:
                    encoded = name.lower().encode()
                    if encoded not in present:
                        headers.append((encoded, value.encode()))
                if path.startswith("/api") and b"cache-control" not in present:
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, incoming, send_wrapper)

    async def _reject(self, send, path: str) -> None:
        headers = [(name.lower().encode(), value.encode()) for name, value in SECURITY_HEADERS]
        if path.startswith("/api"):
            headers.append((b"cache-control", b"no-store"))
        headers.append((b"content-type", b"application/json"))
        await send({"type": "http.response.start", "status": 413, "headers": headers})
        await send({"type": "http.response.body", "body": b'{"detail":"Request too large"}'})
