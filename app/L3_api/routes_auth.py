from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel

from app.L1_infra.secrets_store import verify_password
from app.L3_api.auth_hook import (
    SESSION_COOKIE_NAME,
    is_request_authenticated,
    issue_session_token,
)

router = APIRouter(prefix="/api")


class LoginRequest(BaseModel):
    username: str
    password: str


@router.get("/auth/status")
def get_auth_status(request: Request) -> dict[str, bool]:
    runtime = getattr(request.app.state, "runtime", None)
    auth_enabled = bool(runtime and runtime.server_cfg.auth_enabled)
    return {
        "auth_enabled": auth_enabled,
        "authenticated": is_request_authenticated(request),
    }


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response) -> dict[str, object]:
    runtime = getattr(request.app.state, "runtime", None)
    if runtime is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="服务运行时未就绪",
        )
    if not runtime.server_cfg.auth_enabled:
        return {"ok": True, "auth_enabled": False}

    auth_secrets = runtime.auth_secrets
    if auth_secrets is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="服务端未加载鉴权密钥配置",
        )

    valid_user = payload.username.strip() == auth_secrets.username
    valid_pass = verify_password(payload.password, auth_secrets.password_hash)
    if not (valid_user and valid_pass):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
        )

    token = issue_session_token(auth_secrets)
    forwarded_proto = request.headers.get("x-forwarded-proto", "").lower()
    is_https = forwarded_proto == "https" or request.url.scheme == "https"
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=auth_secrets.session_ttl_sec,
        httponly=True,
        samesite="strict",
        secure=is_https,
        path="/",
    )
    return {"ok": True, "username": auth_secrets.username}


@router.post("/logout")
def logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"ok": True}
