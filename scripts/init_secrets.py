from __future__ import annotations

import argparse
import getpass
from pathlib import Path

from app.L1_infra.secrets_store import save_auth_secrets

DEFAULT_SECRET_PATH = Path(__file__).resolve().parent.parent / "config" / "auth.secret.json"


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize config/auth.secret.json (PBKDF2-SHA256).")
    parser.add_argument("--path", type=Path, default=DEFAULT_SECRET_PATH)
    parser.add_argument("--username", required=True)
    parser.add_argument("--password", default=None, help="Omit to enter securely via prompt")
    parser.add_argument("--ttl-sec", type=int, default=43200)
    args = parser.parse_args()

    password = args.password if args.password is not None else getpass.getpass("Admin password: ")
    saved = save_auth_secrets(
        args.path,
        username=args.username,
        password=password,
        session_ttl_sec=args.ttl_sec,
    )
    print(f"[OK] Saved auth secrets for user={saved.username} ttl={saved.session_ttl_sec}s -> {args.path}")


if __name__ == "__main__":
    main()
