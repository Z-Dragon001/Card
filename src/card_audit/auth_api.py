from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from card_audit.auth import SESSION_COOKIE, SESSION_TTL_SECONDS, request_session_token


router = APIRouter(prefix="/api/auth", tags=["身份认证"])


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


def _auth(request: Request):
    return request.app.state.auth_service


@router.get("/session")
def session(request: Request):
    authenticated = _auth(request).is_authenticated(request_session_token(request))
    return {"authenticated": authenticated, "username": "root" if authenticated else None}


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response):
    auth = _auth(request)
    if not auth.verify_password(payload.username, payload.password):
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    session_token = auth.issue_session()
    response.set_cookie(
        key=SESSION_COOKIE,
        value=session_token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        path="/",
    )
    return {
        "username": "root",
        "expires_in": SESSION_TTL_SECONDS,
        "session_token": session_token,
    }


@router.post("/logout")
def logout(request: Request, response: Response):
    response.delete_cookie(
        key=SESSION_COOKIE,
        path="/",
        secure=request.url.scheme == "https",
        httponly=True,
        samesite="lax",
    )
    return {"ok": True}


@router.put("/password")
def update_password(payload: PasswordChangeRequest, request: Request, response: Response):
    if not _auth(request).change_password(payload.current_password, payload.new_password):
        raise HTTPException(status_code=400, detail="当前密码不正确")
    response.delete_cookie(
        key=SESSION_COOKIE,
        path="/",
        secure=request.url.scheme == "https",
        httponly=True,
        samesite="lax",
    )
    return {"ok": True, "message": "密码已更新，请使用新密码重新登录"}
