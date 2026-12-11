"""GET /version: the commit this image was built from, for the GateKeeper's version check."""
import os
from unittest import TestCase
from unittest.mock import patch

from .test_reports_endpoints import REQUIRED_ENV_VARS


class VersionTests(TestCase):
    def setUp(self):
        for k, v in REQUIRED_ENV_VARS.items():
            os.environ[k] = v

    def client(self):
        from fastapi.testclient import TestClient
        from main import app

        return TestClient(app)   # outside "with": the start-up work doesn't run

    def test_version_reports_the_commit_without_a_sign_in(self):
        with patch.dict(os.environ, {"OPENAGRI_COMMIT": "0a1b2c3d4e5f"}):
            response = self.client().get("/version")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"service": "reporting", "commit": "0a1b2c3d4e5f"})

    def test_an_image_built_without_a_commit_says_so(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("OPENAGRI_COMMIT", None)
            self.assertEqual(self.client().get("/version").json(), {"service": "reporting", "commit": ""})

    def test_version_is_neither_documented_nor_registered_with_the_gatekeeper(self):
        from main import app
        from init_gatekeeper import endpoints_to_register

        self.assertNotIn("/version", app.openapi()["paths"])
        self.assertTrue(all("version" not in str(endpoint) for endpoint in endpoints_to_register()))
