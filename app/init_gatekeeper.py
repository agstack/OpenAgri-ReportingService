"""Registering the report endpoints with GateKeeper at start-up, so GateKeeper can pass requests on."""

import logging

import requests
from requests import RequestException

from core.config import GATEKEEPER_TIMEOUT_SECONDS, settings
from api.api_v1.endpoints import report


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def endpoints_to_register():
    """Every (path, methods) of the report router, the paths under /openagri-report."""
    # Every route of the report router, under its prefix. The routes are read from the router itself, because
    # FastAPI 0.13x and later no longer copies routes into a router that includes them.
    return [("/openagri-report" + route.path, route.methods) for route in report.router.routes]


def _logout(refresh: str) -> None:
    try:
        requests.post(
            url=settings.REPORTING_GATEKEEPER_BASE_URL + "api/logout/",
            json={"refresh": refresh},
            timeout=GATEKEEPER_TIMEOUT_SECONDS,
        )
    except RequestException:
        logger.warning("Couldn't sign out of GateKeeper after registering the endpoints.", exc_info=True)


def register_apis_to_gatekeeper():
    """Signs in to GateKeeper, registers every report endpoint and signs out.

    A GateKeeper that can't be reached or refuses the sign-in is logged and the service starts all the same, without
    its endpoints registered; a refused endpoint is logged and the others are still registered.
    """
    try:
        at = requests.post(
            url=settings.REPORTING_GATEKEEPER_BASE_URL + "api/login/",
            json={
                "username": "{}".format(settings.REPORTING_GATEKEEPER_USERNAME),
                "password": "{}".format(settings.REPORTING_GATEKEEPER_PASSWORD),
            },
            timeout=GATEKEEPER_TIMEOUT_SECONDS,
        )
    except RequestException:
        logger.exception("Couldn't reach GateKeeper at %s, so the endpoints are not registered there.",
                         settings.REPORTING_GATEKEEPER_BASE_URL)
        return

    try:
        tokens = at.json()
    except ValueError:
        tokens = None
    if not isinstance(tokens, dict) or "access" not in tokens or "refresh" not in tokens:
        logger.error("GateKeeper refused to sign in %s (HTTP %s), so the endpoints are not registered there. "
                     "Check REPORTING_GATEKEEPER_USERNAME and REPORTING_GATEKEEPER_PASSWORD.",
                     settings.REPORTING_GATEKEEPER_USERNAME, at.status_code)
        return

    endpoints = endpoints_to_register()
    registered = 0
    for path, methods in endpoints:
        endpoint = f"api/v1/{path.strip('/')}"
        try:
            api_response = requests.post(
                url=settings.REPORTING_GATEKEEPER_BASE_URL + "api/register_service/",
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer {}".format(tokens["access"]),
                },
                json={
                    "base_url": "http://{}:{}/".format(
                        settings.REPORTING_SERVICE_NAME, settings.REPORTING_SERVICE_PORT
                    ),
                    "service_name": settings.REPORTING_SERVICE_NAME,
                    "endpoint": endpoint,
                    "methods": list(methods),
                },
                timeout=GATEKEEPER_TIMEOUT_SECONDS,
            )
        except RequestException:
            logger.exception("Lost GateKeeper while registering %s; %s of %s endpoints were registered.",
                             endpoint, registered, len(endpoints))
            return

        if 200 <= api_response.status_code < 300:
            registered += 1
        else:
            logger.warning("GateKeeper refused to register %s (HTTP %s).", endpoint, api_response.status_code)

    logger.info("Registered %s of %s endpoints with GateKeeper (port %s).", registered, len(endpoints),
                settings.REPORTING_SERVICE_PORT)
    _logout(tokens["refresh"])
