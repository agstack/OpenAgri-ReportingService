"""The service's own accounts, used when it runs without GateKeeper: register, look up and delete."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import Annotated, Any
import logging

from api import deps
from models import User
from schemas import Message, UserCreate, UserMe
from crud import user
from core import settings

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

router = APIRouter()


@router.post("/register/", response_model=Message)
def register(
    user_information: UserCreate, db: Annotated[Session, Depends(deps.get_db)]
) -> Message:
    """Registration API for the service."""
    if settings.REPORTING_USING_GATEKEEPER:
        raise HTTPException(
            status_code=400, detail="Registration is not possible with gatekeeper."
        )

    # When Gatekeeper is not used

    pwd_check = settings.PASSWORD_SCHEMA_OBJ.validate(pwd=user_information.password)
    if not pwd_check:
        raise HTTPException(
            status_code=400,
            detail="Password needs to be at least 8 characters long,"
            "contain at least one uppercase and one lowercase letter, one digit and have no spaces.",
        )

    user_db = user.get_by_email(db=db, email=user_information.email)
    if user_db:
        raise HTTPException(
            status_code=400,
            detail="User with email:{} already exists.".format(user_information.email),
        )

    if user.create(db=db, obj_in=user_information) is None:
        raise HTTPException(
            status_code=500,
            detail="A database error occurred; the account was not saved. Please try again.",
        )

    return Message(message="You have successfully registered to reporting system!")


@router.get("/me/", response_model=UserMe)
def get_me(current_user: Annotated[User, Depends(deps.get_current_user)]) -> Any:
    """Returns user email."""
    if settings.REPORTING_USING_GATEKEEPER:
        raise HTTPException(
            status_code=400, detail="This API can't be called when gatekeeper is used."
        )
    return current_user


@router.delete("/", response_model=Message)
def delete_user(
    current_user: Annotated[User, Depends(deps.get_current_user)],
    db: Annotated[Session, Depends(deps.get_db)],
) -> Message:
    """Delete self from system."""
    if settings.REPORTING_USING_GATEKEEPER:
        raise HTTPException(
            status_code=400, detail="This API can't be called when gatekeeper is used."
        )
    if user.remove(db=db, id=current_user.id) is None:
        raise HTTPException(
            status_code=500,
            detail="A database error occurred; the account was not deleted. Please try again.",
        )

    return Message(message="Successfully deleted user.")
