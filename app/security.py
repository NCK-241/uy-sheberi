import os
import secrets
import tempfile
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

import jwt
from fastapi import Request, Response
from passlib.hash import bcrypt

from .database import DATA_DIR

if TYPE_CHECKING:
    from .models import User


ACCESS_COOKIE = "repair_access"
ACCESS_TOKEN_LIFETIME = timedelta(hours=8)
JWT_ALGORITHM = "HS256"


@lru_cache(maxsize=1)
def secret_key() -> str:
    configured_key = os.environ.get("UY_SHEBERI_SECRET")
    if configured_key:
        return configured_key

    key_path = DATA_DIR / "session.key"
    if not key_path.exists():
        with tempfile.NamedTemporaryFile(
            dir=DATA_DIR, encoding="ascii", mode="w", delete=False
        ) as temporary_key:
            temporary_key.write(secrets.token_urlsafe(48))
            temporary_path = Path(temporary_key.name)
        try:
            key_path.hardlink_to(temporary_path)
        except FileExistsError:
            pass
        finally:
            temporary_path.unlink(missing_ok=True)

    key = key_path.read_text(encoding="ascii").strip()
    if not key:
        raise RuntimeError(f"Session key file is empty: {key_path}")
    return key


def valid_password(password: str) -> bool:
    return "\0" not in password and 8 <= len(password.encode("utf-8")) <= 72


def hash_password(password: str) -> str:
    if not valid_password(password):
        raise ValueError("Password must contain 8–72 UTF-8 bytes and no NUL characters.")
    return bcrypt.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    if not valid_password(password):
        return False
    try:
        return bcrypt.verify(password, password_hash)
    except ValueError:
        return False


def create_access_token(user: "User") -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"sub": str(user.id), "role": user.role, "iat": now, "exp": now + ACCESS_TOKEN_LIFETIME},
        secret_key(),
        algorithm=JWT_ALGORITHM,
    )


def secure_cookies() -> bool:
    return os.environ.get("UY_SHEBERI_SECURE_COOKIES", "").lower() in {"1", "true", "yes"}


def set_auth_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        ACCESS_COOKIE,
        token,
        max_age=int(ACCESS_TOKEN_LIFETIME.total_seconds()),
        httponly=True,
        secure=secure_cookies(),
        samesite="lax",
    )


def clear_auth_cookie(response: Response) -> None:
    response.delete_cookie(ACCESS_COOKIE, httponly=True, secure=secure_cookies(), samesite="lax")


def csrf_token(request: Request) -> str:
    token = request.session.get("csrf_token")
    if token is None:
        token = secrets.token_urlsafe(32)
        request.session["csrf_token"] = token
    return token


def verify_csrf(request: Request, token: str | None) -> bool:
    expected_token = request.session.get("csrf_token")
    return bool(token and expected_token and secrets.compare_digest(token.encode(), expected_token.encode()))
