from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from fastapi import HTTPException, Request, status

from app.L1_infra.secrets_store import AuthSecrets

SESSION_COOKIE_NAME = "krx_breadth_session"


def issue_session_token(auth_secrets: AuthSecrets, *, now_ts: int | None = None) -> str:
    """Create an HMAC-SHA256 signed session cookie token."""
    issued_at = int(time.time()) if now_ts is None else now_ts
    payload = {
        "u": auth_secrets.username,
        "exp": issued_at + auth_secrets.session_ttl_sec,
    }
    raw_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    body_b64 = base64.urlsafe_b64encode(raw_bytes).decode("ascii").rstrip("=")
    sig = hmac.new(
        auth_secrets.session_secret.encode("utf-8"),
        body_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{body_b64}.{sig}"


def verify_session_token(
    token: str | None,
    auth_secrets: AuthSecrets,
    *,
    now_ts: int | None = None,
) -> bool:
    """Verify HMAC-SHA256 signature, username match, and expiration."""
    if not token or "." not in token:
        return False
    body_b64, sig_hex = token.split(".", 1)
    expected_sig = hmac.new(
        auth_secrets.session_secret.encode("utf-8"),
        body_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(sig_hex, expected_sig):
        return False

    padded = body_b64 + "=" * (-len(body_b64) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(payload, dict):
        return False
    if payload.get("u") != auth_secrets.username:
        return False
    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, int):
        return False
    current = int(time.time()) if now_ts is None else now_ts
    return current < exp


def is_request_authenticated(request: Request) -> bool:
    runtime = getattr(request.app.state, "runtime", None)
    if runtime is None:
        return False
    if not runtime.server_cfg.auth_enabled:
        return True
    if runtime.auth_secrets is None:
        return False
    token = request.cookies.get(SESSION_COOKIE_NAME)
    return verify_session_token(token, runtime.auth_secrets)


def verify_request_access(request: Request) -> None:
    """Unified L3 authentication dependency hook (fail-closed when auth_enabled=true)."""
    runtime = getattr(request.app.state, "runtime", None)
    if runtime is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="服务运行时未就绪",
        )
    if not runtime.server_cfg.auth_enabled:
        return
    if runtime.auth_secrets is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="鉴权已启用但尚未配置登录会话密钥",
        )
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not verify_session_token(token, runtime.auth_secrets):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未登录或会话已过期",
        )
