from __future__ import annotations

from fastapi import HTTPException, Request, status


def verify_request_access(request: Request) -> None:
    """
    Unified L3 authentication dependency hook.
    - Local development (`server.yaml -> auth_enabled: false`): pass-through.
    - Pre-deployment (`auth_enabled: true`): fails closed until Cookie session validator is wired.
    """
    runtime = getattr(request.app.state, "runtime", None)
    if runtime is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="服务运行时未就绪",
        )
    if not runtime.server_cfg.auth_enabled:
        return

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="鉴权已启用但尚未配置登录会话密钥",
    )
