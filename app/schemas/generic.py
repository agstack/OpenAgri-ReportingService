"""Schemas shared by the endpoints, and a rule the records' times follow."""

from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel


def utc_if_naive(value):
    """A time with its zone: one sent without (as an uploaded file may) is taken as UTC, so it can be compared with
    the others and shown in the parcel's local time instead of failing the report."""
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


class Message(BaseModel):
    """A short answer for the person who made the request."""
    message: str


class PDF(BaseModel):
    """A report's id, to fetch it with GET /{report_id}/ once it is made."""
    uuid: str


class QualityCertification(BaseModel):
    """The quality certification shown at the end of a field notebook; every field is optional."""
    cert_type: Optional[str] = None
    cert_number: Optional[str] = None
    cert_issuing_body: Optional[str] = None
    cert_issue_date: Optional[str] = None
    cert_expiry_date: Optional[str] = None
    cert_notes: Optional[str] = None
