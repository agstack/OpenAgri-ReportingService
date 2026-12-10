"""Outcome of reports that are made in the background.

The POST endpoints answer with the report id straight away and make the PDF afterwards, so a
failure can't be sent back with that answer. Instead the reason is saved next to where the PDF
would have been (<PDF_DIRECTORY><user>/<id>.error.json) and GET /{report_id}/ returns it, so a
client polling for the PDF learns why there is none instead of waiting for ever.
"""

import json
import logging
import os
from typing import Callable, Optional

from fastapi import HTTPException

from core import settings

logger = logging.getLogger(__name__)

UNEXPECTED_FAILURE = "The report could not be made because of an unexpected error in the reporting service."


def _failure_path(pdf_file_name: str) -> str:
    return f"{settings.PDF_DIRECTORY}{pdf_file_name}.error.json"


def record_failure(pdf_file_name: str, detail: str, status_code: int = 422) -> None:
    """Save why report `pdf_file_name` (<user>/<id>) could not be made."""
    path = _failure_path(pdf_file_name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump({"status_code": status_code, "detail": detail}, f)
    # Readers never see a half-written file.
    os.replace(tmp_path, path)


def read_failure(pdf_file_name: str) -> Optional[dict]:
    """The saved failure of report `pdf_file_name` ({"status_code", "detail"}), or None."""
    try:
        with open(_failure_path(pdf_file_name), encoding="utf-8") as f:
            failure = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(failure, dict) or not failure.get("detail"):
        return None
    status_code = failure.get("status_code")
    if status_code not in (422, 500):
        status_code = 500
    return {"status_code": status_code, "detail": str(failure["detail"])}


def run_report(task: Callable, pdf_file_name: str, **kwargs) -> None:
    """Make a report in the background and record why, if it fails.

    A failure raised as HTTPException keeps its message: 4xx becomes 422 (the report can't be
    made from what was asked or found), 5xx stays 500. Anything else is logged and recorded
    as 500 with a general message, so no internals reach the client.
    """
    try:
        task(pdf_file_name=pdf_file_name, **kwargs)
    except HTTPException as e:
        status_code = 500 if e.status_code >= 500 else 422
        detail = (
            e.detail if isinstance(e.detail, str) and e.detail else UNEXPECTED_FAILURE
        )
        if status_code == 500:
            # Keeps the traceback of the error behind it, if any.
            logger.exception(f"Report {pdf_file_name} failed: {detail}")
        else:
            logger.warning(f"Report {pdf_file_name} failed: {detail}")
        _safe_record(pdf_file_name, detail, status_code)
    except Exception:
        logger.exception(f"Report {pdf_file_name} failed unexpectedly")
        _safe_record(pdf_file_name, UNEXPECTED_FAILURE, 500)


def _safe_record(pdf_file_name: str, detail: str, status_code: int) -> None:
    try:
        record_failure(pdf_file_name, detail, status_code)
    except Exception:
        logger.exception(f"Could not record the failure of report {pdf_file_name}")
