"""Tokens and passwords for the service's own accounts (used without GateKeeper)."""

from datetime import datetime, timedelta
from typing import Any, Union
from .config import settings
from passlib.context import CryptContext

import jwt

ALGORITHM = "HS256"
pwd_context = CryptContext(schemes=["argon2"])


def create_access_token(
    subject: Union[str, Any], expires_delta: timedelta = None
) -> str:
    """A signed token for `subject` that expires after `expires_delta` (eight days when not given)."""
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=int(60 * 24 * 8))
    to_encode = {"exp": expire, "sub": str(subject)}
    encoded_jwt = jwt.encode(
        payload=to_encode, key=settings.JWT_SIGNING_KEY, algorithm=ALGORITHM
    )
    return encoded_jwt


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Whether a password matches its stored hash."""
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    """The hash under which a password is stored (Argon2)."""
    return pwd_context.hash(password)
