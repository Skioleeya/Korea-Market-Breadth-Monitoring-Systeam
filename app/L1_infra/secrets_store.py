from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.L1_infra.config_loader import ConfigError

PBKDF2_PREFIX = "pbkdf2_sha256"


@dataclass(frozen=True)
class AuthSecrets:
    username: str
    password_hash: str
    session_secret: str
    session_ttl_sec: int


def hash_password(password: str, *, iterations: int = 200_000) -> str:
    """Create a salted PBKDF2-SHA256 password hash string."""
    if not password:
        raise ValueError("Password must not be empty")
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), iterations)
    return f"{PBKDF2_PREFIX}${iterations}${salt}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored pbkdf2_sha256 hash in constant time."""
    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != PBKDF2_PREFIX:
        return False
    try:
        iterations = int(parts[1])
    except ValueError:
        return False
    salt = parts[2]
    expected_hex = parts[3]
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), iterations)
    return hmac.compare_digest(digest.hex(), expected_hex)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.tmp.{os.getpid()}"
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    try:
        tmp_path.write_text(serialized, encoding="utf-8")
        if os.name == "posix":
            os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def load_auth_secrets(path: Path) -> AuthSecrets:
    label = path.as_posix()
    if not path.is_file():
        raise ConfigError(f"配置缺失: 鉴权密钥文件不存在 {label}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"配置非法: {label} JSON 解析失败: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"配置非法: {label} 根节点必须为 JSON 对象")

    username = raw.get("username")
    password_hash = raw.get("password_hash")
    session_secret = raw.get("session_secret")
    session_ttl_sec = raw.get("session_ttl_sec")

    if not isinstance(username, str) or not username.strip():
        raise ConfigError(f"配置非法: {label} 缺少非空字符串键 username")
    if not isinstance(password_hash, str) or not password_hash.startswith(f"{PBKDF2_PREFIX}$"):
        raise ConfigError(f"配置非法: {label} password_hash 必须为 pbkdf2_sha256 格式")
    if not isinstance(session_secret, str) or len(session_secret) < 16:
        raise ConfigError(f"配置非法: {label} session_secret 长度必须 >= 16")
    if isinstance(session_ttl_sec, bool) or not isinstance(session_ttl_sec, int) or session_ttl_sec < 60:
        raise ConfigError(f"配置非法: {label} session_ttl_sec 必须为 >= 60 的整数")

    return AuthSecrets(
        username=username.strip(),
        password_hash=password_hash,
        session_secret=session_secret,
        session_ttl_sec=session_ttl_sec,
    )


def save_auth_secrets(
    path: Path,
    *,
    username: str,
    password: str,
    session_ttl_sec: int,
    session_secret: str | None = None,
) -> AuthSecrets:
    secret = session_secret or secrets.token_hex(32)
    pw_hash = hash_password(password)
    payload = {
        "username": username.strip(),
        "password_hash": pw_hash,
        "session_secret": secret,
        "session_ttl_sec": session_ttl_sec,
    }
    _atomic_write_json(path, payload)
    return AuthSecrets(
        username=payload["username"],
        password_hash=pw_hash,
        session_secret=secret,
        session_ttl_sec=session_ttl_sec,
    )
