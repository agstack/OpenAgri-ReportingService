"""Helpers for the reports: date filters for Farm Calendar, tokens, and the older PDF layout."""

import datetime
import logging
import os

import jwt
import requests
from fpdf import FPDF
from requests import RequestException

from core import settings
from utils.json_handler import make_get_request

logger = logging.getLogger(__name__)


def notify_stress_test_callback(pdf_file_name: str):
    """Notify the configured stress test URL that a report's PDF is ready.

    No-op unless ENABLE_STRESS_TEST_NOTIFICATIONS + STRESS_TEST_CALLBACK_URL
    are set; failures are logged, never raised, so they can't break report
    generation itself.
    """
    if not (settings.ENABLE_STRESS_TEST_NOTIFICATIONS and settings.STRESS_TEST_CALLBACK_URL):
        return
    try:
        requests.post(
            settings.STRESS_TEST_CALLBACK_URL,
            json={"uuid": pdf_file_name.split("/")[-1], "status": "ready"},
            timeout=5,
        )
    except RequestException as e:
        logger.warning(f"Stress test callback failed: {e}")


def add_fonts(pdf):
    """Adds FreeSerif (regular and bold) to a PDF of the older layout."""
    fonts_folder_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "fonts"
    )

    pdf.add_font(
        "FreeSerif", "", os.path.join(fonts_folder_path, "FreeSerif.ttf"), uni=True
    )
    pdf.add_font(
        "FreeSerif", "B", os.path.join(fonts_folder_path, "FreeSerifBold.ttf"), uni=True
    )


class EX(FPDF):
    """The older PDF layout, used by the standalone observation report: logo header and EU funding footer."""
    def header(self):
        """The logo at the top right."""
        image_path = os.path.join(settings.PROJECT_ROOT, "assets", "logo.png")
        self.image(
            image_path,
            w=40.0,
            keep_aspect_ratio=True,
            x=160,
        )

    def footer(self):
        """The EU flag and funding note."""
        self.set_y(-15)
        self.set_font("FreeSerif", "", 7)
        acknowledgement_text = (
            "\n"
            "            \tOpenAgri has received funding from the EU's Horizon Europe research"
            " and  innovation programme under Grant Agreement no. 101134083. This output "
            "reflects\n"
            "            only the author's view and the European Commission cannot be held "
            "responsible for any use that may be made of the information contained therein.\n"
            "        "
        )
        image_path = os.path.join(settings.PROJECT_ROOT, "assets", "eu.png")
        self.image(image_path, x=self.x, y=self.y, w=20)
        self.set_x(self.get_x()+10)
        self.multi_cell(200, 2, acknowledgement_text, border=0, align="J")


def decode_jwt_token(token: str) -> dict:
    """Decode JWT token.

    :param token: JWT token (str)

    :return: Dictionary with decoded information
    """
    decoded = jwt.decode(token, options={"verify_signature": False})
    return decoded


def farm_calendar_to_date(to_date: datetime.date) -> str:
    """Farm Calendar's toDate filter for a report that runs up to and including `to_date`.

    Farm Calendar keeps activities that start on or before toDate and reads a bare date as
    midnight at the start of that day, so "toDate=2026-12-04" would leave out everything later
    on 4 December. The last moment of the day keeps the whole day without reaching into the
    next one (activities recorded without a time start at midnight).
    """
    return datetime.datetime.combine(to_date, datetime.time.max).isoformat()


def decode_dates_filters(
    params: dict, from_date: datetime.date = None, to_date: datetime.date = None
):
    """Add a report's period to Farm Calendar list filters; both dates are included."""
    try:
        if from_date:
            from_date = from_date.strftime("%Y-%m-%d")
            params["fromDate"] = from_date
        if to_date:
            params["toDate"] = farm_calendar_to_date(to_date)
    except (AttributeError, TypeError, ValueError) as e:
        logger.info(
            f"Error in parsing date: {e}. Request will be sent without date filters."
        )


def get_farm_operation_data(
    id: str, token: dict[str, str], params: dict, observations: list, materials: list
):
    """Fetches observations and material-related data for a farm operation."""
    base_url = settings.REPORTING_FARMCALENDAR_BASE_URL
    urls = settings.REPORTING_FARMCALENDAR_URLS

    # Fetch and append observations
    obs_url = f'{base_url}{urls["operations"]}{id}{urls["observations"]}'
    observations_local = make_get_request(url=obs_url, token=token, params=params)
    if observations_local:
        observations.extend(observations_local)

    # Fetch and append materials
    material_url = f'{base_url}{urls["operations"]}{id}{urls["materials"]}'
    materials_partials = make_get_request(url=material_url, token=token, params=params)
    if materials_partials:
        materials.extend(materials_partials)

    # Fetch and append irrigation operations
    irrigation_url = f'{base_url}{urls["operations"]}{id}{urls["irrigations"]}'
    irrigation_ops = make_get_request(url=irrigation_url, token=token, params=params)
    if irrigation_ops:
        materials.extend(irrigation_ops)

    # Fetch and append compost turning operations
    turn_url = f'{base_url}{urls["operations"]}{id}{urls["turning_operations"]}'
    compost_turning_ops = make_get_request(url=turn_url, token=token, params=params)
    if compost_turning_ops:
        materials.extend(compost_turning_ops)
