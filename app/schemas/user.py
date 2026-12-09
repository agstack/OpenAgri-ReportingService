"""Schemas of the service's own accounts."""

from pydantic import BaseModel, EmailStr


class UserCreate(BaseModel):
    """A new account: e-mail address and password."""
    email: EmailStr
    password: str


class UserUpdate(BaseModel):
    """A new password for an account."""
    password: str


class UserMe(BaseModel):
    """The signed-in account's e-mail address."""
    email: str

    class Config:
        """Read from the database model's attributes."""
        from_attributes = True
