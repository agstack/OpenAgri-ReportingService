"""
Registration of the report endpoints with GateKeeper at start-up.

GateKeeper is replaced by a fake that answers the sign-in and records every request, so nothing leaves the test.
The registration reads the routes of the report router; FastAPI 0.13x and later no longer copies routes into a
router that includes them, which broke start-up in another service once, so this is checked here.
"""
import os
from unittest import TestCase
from unittest.mock import patch

from .test_reports_endpoints import REQUIRED_ENV_VARS


class _Answer:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class TestGatekeeperRegistration(TestCase):
    def setUp(self):
        for k, v in REQUIRED_ENV_VARS.items():
            os.environ[k] = v

    def _register(self):
        import init_gatekeeper

        calls = []

        def fake_post(url, headers=None, json=None, **kwargs):
            calls.append((url, json))
            return _Answer({"access": "access-token", "refresh": "refresh-token"} if url.endswith("api/login/") else {})

        with patch.object(init_gatekeeper.requests, "post", side_effect=fake_post):
            init_gatekeeper.register_apis_to_gatekeeper()
        return calls

    def test_every_report_route_is_registered_under_its_prefix(self):
        from api.api_v1.endpoints import report

        calls = self._register()
        registered = {
            (body["endpoint"], tuple(sorted(body["methods"])))
            for url, body in calls
            if url.endswith("api/register_service/")
        }
        expected = {
            ("api/v1/" + ("/openagri-report" + route.path).strip("/"), tuple(sorted(route.methods)))
            for route in report.router.routes
        }
        self.assertEqual(registered, expected)
        self.assertTrue(registered)

    def test_signs_in_first_and_signs_out_at_the_end(self):
        calls = self._register()
        self.assertTrue(calls[0][0].endswith("api/login/"))
        self.assertTrue(calls[-1][0].endswith("api/logout/"))
        self.assertEqual(calls[-1][1], {"refresh": "refresh-token"})
