"""FastAPI application factory."""

from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.api.ratelimit import RateLimiter
from backend.api.routes import analyst, auth, datasets
from backend.config import Settings
from backend.db import AppContext, build_context
from backend.logging_config import configure_logging, request_id_var

log = logging.getLogger("tdb.http")


def _error(status: int, code: str, message: str, details=None) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "request_id": request_id_var.get()}}
    if details is not None:
        body["error"]["details"] = details
    return JSONResponse(body, status_code=status)


def create_app(settings: Settings | None = None, ctx: AppContext | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    configure_logging(settings.log_level)
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        for e in {id(x): x for x in (app.state.ctx.engine, app.state.ctx.analysis_engine, app.state.ctx.ro_engine)}.values():
            e.dispose()  # release pooled connections (the read-only role has a connection cap)

    app = FastAPI(title="TheDataBreakdown", version="0.1.0", lifespan=lifespan, docs_url="/api/docs" if settings.env != "production" else None,
                  redoc_url=None, openapi_url="/api/openapi.json" if settings.env != "production" else None)
    app.state.ctx = ctx or build_context(settings)
    app.state.auth_limiter = RateLimiter(settings.auth_rate_limit, 60)
    app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins), allow_credentials=False,
                       allow_methods=["GET", "POST", "DELETE"], allow_headers=["Authorization", "Content-Type"])

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        rid = request.headers.get("x-request-id", "")[:64] or uuid.uuid4().hex[:16]
        token = request_id_var.set(rid)
        t0 = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            log.exception("unhandled error", extra={"fields": {"path": request.url.path, "method": request.method}})
            response = _error(500, "internal_error", "Something went wrong on our side.")
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        log.info("request", extra={"fields": {
            "method": request.method, "path": request.url.path, "status": response.status_code,
            "ms": round((time.perf_counter() - t0) * 1000)}})
        request_id_var.reset(token)
        return response

    @app.exception_handler(HTTPException)
    async def http_exc(_: Request, exc: HTTPException):
        d = exc.detail
        if isinstance(d, dict) and "code" in d:
            return _error(exc.status_code, d["code"], d.get("message", ""))
        return _error(exc.status_code, "http_error", str(d))

    @app.exception_handler(RequestValidationError)
    async def validation_exc(_: Request, exc: RequestValidationError):
        details = [{"field": ".".join(str(p) for p in e["loc"][1:]), "message": e["msg"]} for e in exc.errors()]
        return _error(422, "validation_error", "The request was invalid.", details)

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    app.include_router(auth.router)
    app.include_router(datasets.router)
    app.include_router(analyst.router)
    return app


def app_factory() -> FastAPI:  # uvicorn --factory backend.main:app_factory
    return create_app()
