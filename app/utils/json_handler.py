"""Reading Farm Calendar (and other services) through GateKeeper."""

import logging
from typing import Dict, Optional, Union

import requests
from requests import RequestException

from core import settings
from core.config import FARM_CALENDAR_TIMEOUT_SECONDS

logger = logging.getLogger(__name__)


def make_get_request(
    url: str,
    params: Optional[Dict[str, Union[str, int, float]]] = None,
    token: Optional[Dict[str, str]] = None,
) -> Union[dict, str] | None:
    """Makes a GET request with custom parameters and headers.

    Args:
        url (str): The base URL for the request
        params (Dict[str, Union[str, int, float]], optional): Query parameters to append to URL
        token (Dict[str, str], optional): Token to be sent to request

    Returns:
        requests.Response: JSON response from the request

    Raises:
        ValueError: For invalid input parameters
    """
    base_url = f"{settings.REPORTING_GATEKEEPER_BASE_URL}{url}"
    headers = None
    if token:
        headers = {
            "Content-Type": "application/json",
            "Authorization": "Bearer {}".format(token),
        }

    try:
        response = requests.get(base_url, params=params, headers=headers, timeout=FARM_CALENDAR_TIMEOUT_SECONDS)
        response.raise_for_status()
        return response.json()

    except RequestException as e:
        # The caller decides what a missing answer means; the cause is kept here.
        logger.warning(f"Couldn't read {url} through GateKeeper: {e}")
        return None
