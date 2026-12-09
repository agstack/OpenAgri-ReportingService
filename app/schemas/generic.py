"""Schemas shared by the endpoints."""

from typing import Optional

from pydantic import BaseModel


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
