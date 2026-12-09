"""Schemas of a sign-in's token."""

from typing import Optional

from pydantic import BaseModel


class Token(BaseModel):
    """The access token of a sign-in."""
    access_token: str
    token_type: str


class TokenPayload(BaseModel):
    """What a token says: the account's id."""
    sub: Optional[int] = None
