"""FastAPI dependencies: app context, authentication, ownership checks."""

from __future__ import annotations

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.db import AppContext
from backend.models.orm import Dataset, User
from backend.services import datasets as ds_service
from backend.services.security import decode_token

bearer = HTTPBearer(auto_error=False)


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx


def current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer), ctx: AppContext = Depends(get_ctx)
) -> User:
    if creds is None:
        raise HTTPException(401, detail={"code": "unauthenticated", "message": "Sign in required."})
    uid = decode_token(creds.credentials, ctx.settings.secret_key)
    if uid is None:
        raise HTTPException(401, detail={"code": "invalid_token", "message": "Session expired or invalid."})
    with ctx.session() as s:
        user = s.get(User, uid)
    if user is None:
        raise HTTPException(401, detail={"code": "invalid_token", "message": "Session expired or invalid."})
    return user


def owned_dataset(dataset_id: str, user: User = Depends(current_user), ctx: AppContext = Depends(get_ctx)) -> Dataset:
    """404 (not 403) for other users' datasets, so ids can't be probed."""
    with ctx.session() as s:
        try:
            return ds_service.get_owned(s, user.id, dataset_id)
        except ds_service.NotFound:
            raise HTTPException(404, detail={"code": "not_found", "message": "Dataset not found."}) from None


def ready_dataset(ds: Dataset = Depends(owned_dataset)) -> Dataset:
    if ds.status != "ready":
        code = "processing_failed" if ds.status == "failed" else "not_ready"
        raise HTTPException(409, detail={"code": code, "message": ds.error or "The dataset is still being processed."})
    return ds
