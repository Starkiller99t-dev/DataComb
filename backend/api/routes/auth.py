from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend.api.deps import current_user, get_ctx
from backend.api.ratelimit import auth_limit
from backend.api.schemas import Credentials, TokenOut, UserOut
from backend.db import AppContext
from backend.models.orm import User
from backend.services.security import DUMMY_HASH, create_token, hash_password, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", response_model=TokenOut, status_code=201, dependencies=[Depends(auth_limit)])
def register(body: Credentials, ctx: AppContext = Depends(get_ctx)):
    if not ctx.settings.allow_registration:
        raise HTTPException(403, detail={"code": "registration_closed", "message": "Registration is disabled."})
    try:
        with ctx.session() as s:
            user = User(email=body.email, password_hash=hash_password(body.password))
            s.add(user)
            s.commit()
            uid = user.id
    except IntegrityError:
        raise HTTPException(409, detail={"code": "email_taken", "message": "That email is already registered."}) from None
    return TokenOut(access_token=create_token(uid, ctx.settings.secret_key, ctx.settings.token_ttl_minutes))


@router.post("/login", response_model=TokenOut, dependencies=[Depends(auth_limit)])
def login(body: Credentials, ctx: AppContext = Depends(get_ctx)):
    with ctx.session() as s:
        user = s.scalar(select(User).where(User.email == body.email))
    ok = verify_password(body.password, user.password_hash if user else DUMMY_HASH)  # constant-ish time
    if not user or not ok:
        raise HTTPException(401, detail={"code": "bad_credentials", "message": "Incorrect email or password."})
    return TokenOut(access_token=create_token(user.id, ctx.settings.secret_key, ctx.settings.token_ttl_minutes))


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return UserOut(id=user.id, email=user.email)
