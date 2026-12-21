"""Tiny in-memory sliding-window limiter for auth endpoints (single process; use Redis/gateway at scale)."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request


class RateLimiter:
    def __init__(self, limit: int, window_seconds: int):
        self.limit, self.window = limit, window_seconds
        self.hits: dict[str, deque[float]] = defaultdict(deque)
        self.lock = threading.Lock()

    def __call__(self, request: Request) -> None:
        key = request.client.host if request.client else "unknown"
        now = time.monotonic()
        with self.lock:
            q = self.hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                raise HTTPException(429, detail={"code": "rate_limited", "message": "Too many attempts. Try again soon."})
            q.append(now)


def auth_limit(request: Request) -> None:
    """Dependency: applies the per-app auth limiter (configured in create_app)."""
    request.app.state.auth_limiter(request)
