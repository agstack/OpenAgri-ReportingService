"""Dependencies shared by the endpoints: the database session and the signed-in account."""

import logging
from typing import Annotated, Generator

import requests
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
import jwt
from pydantic import ValidationError
from requests import RequestException
from sqlalchemy.orm import Session

from crud import user

from core import security
from core.config import GATEKEEPER_TIMEOUT_SECONDS, settings
from db.session import SessionLocal

reusable_oauth2 = OAuth2PasswordBearer(tokenUrl="/api/v1/login/access-token/")

logger = logging.getLogger(__name__)


def get_db() -> Generator:
    """A database session for one request, closed when the request is done."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_current_user(
    db: Annotated[Session, Depends(get_db)], token: Annotated[str, Depends(reusable_oauth2)]
):
    """The signed-in account: the bearer token once GateKeeper accepts it, or the own user without GateKeeper.

    A GateKeeper that can't be reached gets 503; a token it refuses gets 400.
    """
    try:
        if settings.REPORTING_USING_GATEKEEPER:
            try:
                response = requests.post(
                    url=settings.REPORTING_GATEKEEPER_BASE_URL + "api/validate_token/",
                    headers={"Content-Type": "application/json"},
                    json={"token": token, "token_type": "access"},
                    timeout=GATEKEEPER_TIMEOUT_SECONDS,
                )
            except RequestException as error:
                logger.warning("Couldn't reach GateKeeper to check a token: %s", error)
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="GateKeeper can't be reached to check the sign-in. Please try again later.",
                ) from error

            if str(response.status_code)[0] != "2":
                raise HTTPException(status_code=400, detail="Error, bad jwt token.")
            return token
        else:
            payload = jwt.decode(
                token, settings.JWT_SIGNING_KEY, algorithms=[security.ALGORITHM]
            )
            user_db = user.get(db, id=payload["sub"])
            if not user_db:
                raise HTTPException(status_code=404, detail="User not found")
            return user_db

    except (jwt.PyJWTError, ValidationError) as error:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Could not validate credentials",
        ) from error
