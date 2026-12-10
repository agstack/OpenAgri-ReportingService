"""
What the service does when something outside it fails: GateKeeper, Farm Calendar or the database.

A GateKeeper that can't be reached gets a clear 503 instead of an internal error, every call to GateKeeper and Farm
Calendar has a time limit, start-up carries on (and logs why) when GateKeeper refuses or is down, and a write the
database refuses is rolled back, logged and answered with an error instead of a success message.
"""
import logging
import os
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from .test_reports_endpoints import REQUIRED_ENV_VARS


class _Answer:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("not JSON")
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")


class FailureTests(TestCase):
    def setUp(self):
        for k, v in REQUIRED_ENV_VARS.items():
            os.environ[k] = v

    def patch(self, obj, attr, value=None):
        patcher = patch.object(obj, attr, MagicMock() if value is None else value)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def client(self):
        from fastapi.testclient import TestClient
        from main import app

        return TestClient(app, raise_server_exceptions=False)

    # --- GateKeeper ---------------------------------------------------------------------------------------

    def test_a_gatekeeper_that_cannot_be_reached_is_a_503_not_an_internal_error(self):
        from api import deps

        self.patch(deps.requests, "post", MagicMock(side_effect=requests.ConnectionError("down")))
        response = self.client().post("/api/v1/openagri-report/irrigation-report/",
                                      headers={"Authorization": "Bearer t"})

        assert response.status_code == 503
        assert response.json()["detail"] == "GateKeeper can't be reached to check the sign-in. Please try again later."

    def test_signing_in_while_gatekeeper_is_down_is_a_503(self):
        from api.api_v1.endpoints import login

        self.patch(login.requests, "post", MagicMock(side_effect=requests.Timeout("no answer")))
        response = self.client().post("/api/v1/login/access-token/", data={"username": "u", "password": "p"})

        assert response.status_code == 503
        assert "GateKeeper can't be reached to sign in" in response.json()["detail"]

    def test_token_checks_and_sign_ins_have_a_time_limit(self):
        from api import deps
        from api.api_v1.endpoints import login
        from core.config import GATEKEEPER_TIMEOUT_SECONDS

        # Both modules use the same requests module, so the calls are made one after the other.
        with patch.object(deps.requests, "post", MagicMock(return_value=_Answer(400, {}))) as check:
            self.client().get("/api/v1/openagri-report/some-report/", headers={"Authorization": "Bearer t"})
        with patch.object(login.requests, "post", MagicMock(return_value=_Answer(401, {}))) as sign_in:
            self.client().post("/api/v1/login/access-token/", data={"username": "u", "password": "p"})

        assert check.call_args.kwargs["timeout"] == GATEKEEPER_TIMEOUT_SECONDS
        assert sign_in.call_args.kwargs["timeout"] == GATEKEEPER_TIMEOUT_SECONDS

    # --- Registration at start-up -------------------------------------------------------------------------

    def _register(self, answer_for):
        import init_gatekeeper

        calls = []

        def fake_post(url, headers=None, json=None, **kwargs):
            calls.append((url, json, kwargs.get("timeout")))
            return answer_for(url, json)

        with patch.object(init_gatekeeper.requests, "post", side_effect=fake_post):
            init_gatekeeper.register_apis_to_gatekeeper()
        return calls

    def test_a_refused_sign_in_is_logged_and_start_up_goes_on(self):
        with self.assertLogs("init_gatekeeper", logging.ERROR) as logs:
            calls = self._register(lambda url, body: _Answer(401, {"detail": "No active account found"}))

        assert len(calls) == 1  # the sign-in only: nothing is registered
        assert "GateKeeper refused to sign in" in logs.output[0]

    def test_an_unreachable_gatekeeper_is_logged_and_start_up_goes_on(self):
        def unreachable(url, body):
            raise requests.ConnectionError("no route")

        with self.assertLogs("init_gatekeeper", logging.ERROR) as logs:
            calls = self._register(unreachable)

        assert len(calls) == 1
        assert "Couldn't reach GateKeeper" in logs.output[0]

    def test_a_refused_endpoint_is_logged_and_the_others_are_registered(self):
        from core.config import GATEKEEPER_TIMEOUT_SECONDS
        from init_gatekeeper import endpoints_to_register

        def answer_for(url, body):
            if url.endswith("api/register_service/") and body["endpoint"].endswith("irrigation-report"):
                return _Answer(400, {})
            return _Answer(200, {"access": "a", "refresh": "r"})

        with self.assertLogs("init_gatekeeper", logging.INFO) as logs:
            calls = self._register(answer_for)

        registrations = [url for url, _, _ in calls if url.endswith("api/register_service/")]
        assert len(registrations) == len(endpoints_to_register())
        assert any("refused to register api/v1/openagri-report/irrigation-report" in line for line in logs.output)
        assert any(f"Registered {len(registrations) - 1} of {len(registrations)} endpoints" in line for line in logs.output)
        assert calls[-1][0].endswith("api/logout/")
        assert {timeout for _, _, timeout in calls} == {GATEKEEPER_TIMEOUT_SECONDS}

    # --- Farm Calendar ------------------------------------------------------------------------------------

    def test_farm_calendar_reads_have_a_time_limit_and_failures_are_logged(self):
        from core.config import FARM_CALENDAR_TIMEOUT_SECONDS
        from utils import json_handler

        get = self.patch(json_handler.requests, "get", MagicMock(return_value=_Answer(503, {})))
        with self.assertLogs("utils.json_handler", logging.WARNING) as logs:
            answer = json_handler.make_get_request("api/proxy/farmcalendar/api/v1/FarmParcels/", token="t")

        assert answer is None
        assert get.call_args.kwargs["timeout"] == FARM_CALENDAR_TIMEOUT_SECONDS
        assert "Couldn't read api/proxy/farmcalendar/api/v1/FarmParcels/" in logs.output[0]

    # --- The database -------------------------------------------------------------------------------------

    def test_a_failed_save_is_rolled_back_logged_and_reported_as_nothing_saved(self):
        from sqlalchemy.exc import OperationalError

        from crud import user
        from schemas import UserCreate

        db = MagicMock()
        db.commit.side_effect = OperationalError("COMMIT", {}, Exception("the database went away"))
        with self.assertLogs("crud.base", logging.ERROR) as logs:
            saved = user.create(db=db, obj_in=UserCreate(email="a@example.org", password="Secret123"))

        assert saved is None
        db.rollback.assert_called_once()
        assert "Couldn't save a User" in logs.output[0]

    def test_registering_without_gatekeeper_reports_a_database_failure(self):
        from api import deps
        from api.api_v1.endpoints import user as user_endpoints
        from core import settings
        from main import app

        self.patch(settings, "REPORTING_USING_GATEKEEPER", False)
        self.patch(user_endpoints.user, "get_by_email", MagicMock(return_value=None))
        self.patch(user_endpoints.user, "create", MagicMock(return_value=None))
        app.dependency_overrides[deps.get_db] = lambda: MagicMock()
        self.addCleanup(app.dependency_overrides.clear)
        response = self.client().post("/api/v1/user/register/", json={"email": "a@example.org", "password": "Secret123"})

        assert response.status_code == 500
        assert "the account was not saved" in response.json()["detail"]

    # --- Reports --------------------------------------------------------------------------------------------

    def test_without_gatekeeper_a_report_needs_its_records_uploaded(self):
        from fastapi import HTTPException

        from api.api_v1.endpoints import report
        from core import settings

        self.patch(settings, "REPORTING_USING_GATEKEEPER", False)
        with self.assertRaises(HTTPException) as refused:
            report._new_report(MagicMock(id=7), data=None)
        assert refused.exception.status_code == 400

        report_id, file_name = report._new_report(MagicMock(id=7), data=MagicMock())
        assert file_name == f"7/{report_id}"

    def test_with_gatekeeper_a_report_belongs_to_the_signed_in_user(self):
        import jwt

        from api.api_v1.endpoints import report

        token = jwt.encode({"user_id": "u-42"}, "any key", algorithm="HS256")
        report_id, file_name = report._new_report(token)
        assert file_name == f"u-42/{report_id}"
