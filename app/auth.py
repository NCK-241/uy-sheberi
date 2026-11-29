from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .database import get_db
from .models import User
from .security import (
    ACCESS_COOKIE,
    JWT_ALGORITHM,
    clear_auth_cookie,
    create_access_token,
    csrf_token,
    hash_password,
    secret_key,
    set_auth_cookie,
    verify_csrf,
    verify_password,
)


oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token", auto_error=False)
_DUMMY_PASSWORD_HASH = "$2b$12$Gy3KKAHGDfKGjdWe6Pe6JeuFSTqoyFoU/X6PB8GWVH3KdZW2mW/gW"


def find_user(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == email.strip().casefold()))


def authenticate(db: Session, email: str, password: str) -> User | None:
    user = find_user(db, email)
    password_hash = user.password_hash if user is not None else _DUMMY_PASSWORD_HASH
    if verify_password(password, password_hash) and user is not None and user.is_active:
        return user
    return None


def current_user(
    request: Request,
    db: Session = Depends(get_db),
    token: Annotated[str | None, Depends(oauth2_scheme)] = None,
) -> User | None:
    if token is None:
        token = request.cookies.get(ACCESS_COOKIE)
    if not token:
        return None

    try:
        payload = jwt.decode(
            token,
            secret_key(),
            algorithms=[JWT_ALGORITHM],
            options={"require": ("sub", "role", "iat", "exp")},
        )
        user_id = int(payload["sub"])
    except (jwt.InvalidTokenError, ValueError, TypeError):
        return None
    if not 0 < user_id <= 2**63 - 1:
        return None

    user = db.get(User, user_id)
    if user is not None and user.is_active and user.role == payload["role"]:
        return user
    return None


def require_api_user(user: Annotated[User | None, Depends(current_user)]) -> User:
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Кіру қажет.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_api_admin(user: Annotated[User, Depends(require_api_user)]) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Әкімші рұқсаты қажет.")
    return user
