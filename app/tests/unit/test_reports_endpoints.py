from unittest import TestCase
from unittest.mock import patch, MagicMock

from fastapi import HTTPException
import os

REQUIRED_ENV_VARS = {
    "REPORTING_GATEKEEPER_USERNAME": "mock_user",
    "REPORTING_GATEKEEPER_PASSWORD": "mock_pass",
    "REPORTING_BACKEND_CORS_ORIGINS": '["*"]',
    "REPORTING_POSTGRES_USER": "mock_pg_user",
    "REPORTING_POSTGRES_PASSWORD": "mock_pg_pass",
    "REPORTING_POSTGRES_DB": "mock_db",
    "REPORTING_POSTGRES_HOST": "mock_host",
    "REPORTING_POSTGRES_PORT": "5432",
    "REPORTING_SERVICE_NAME": "mock_service",
    "REPORTING_SERVICE_PORT": "8000",
    "REPORTING_GATEKEEPER_BASE_URL": "http://mock.gatekeeper",
    "JWT_ACCESS_TOKEN_EXPIRATION_TIME": "3600",
    "JWT_SIGNING_KEY": "mock_jwt_secret",
    "PDF_DIRECTORY": "/",
    "REPORTING_USING_GATEKEEPER": "True"
}

# TestReportAPI Class that will be used for unit test of report endpoints
class TestReportAPI(TestCase):

    CORRECT_TOKEN = 'eyJhbGciOiJIUzI1NiJ9.eyJJc3N1ZXIiOiJJc3N1ZXIifQ.HLkw6rgYSwcv0sE69OKiNQFvHoo-6VqlxC5nKuMmftg'
    WRONG_TOKEN = "ayJhbGciOiJIUzI1NiJ9.eyJJc3N1ZXIiOiJJc3N1ZXIifQ.HLkw6rgYSwcv0sE69OKiNQFvHoo-6VqlxC5nKuMmftg"
    BASE_URL = "/api/v1/openagri-report"

    @staticmethod
    def user_login(token):
        if token == TestReportAPI.CORRECT_TOKEN:
            return ""
        else:
            raise HTTPException(status_code=401, detail='Not Auth!')


    def patch(self, obj, attr, value = None):
        if value is None:
            value = MagicMock()
        patcher = patch.object(obj, attr, value)
        self.addCleanup(patcher.stop)
        return patcher.start()


    def setUp(self):
        for k, v in REQUIRED_ENV_VARS.items():
            os.environ[k] = v

        super().setUpClass()
        from main import app
        from api.api_v1.endpoints import report
        from fastapi.testclient import TestClient
        from api.deps import get_current_user

        app.dependency_overrides[get_current_user] = TestReportAPI.user_login
        self.patch(
            report,
            "decode_jwt_token",
            MagicMock(return_value={"user_id": "123"})
        )
        self.client=TestClient(app)


    def test_get_report_endpoint_not_auth(self):
        response = self.client.get(f"{TestReportAPI.BASE_URL}/123/", headers={"X-Token": "OK"},
                              params={"token": TestReportAPI.WRONG_TOKEN})
        assert response.status_code == 401

    def test_get_report_endpoint_auth_in_progress(self):
        response = self.client.get(f"{TestReportAPI.BASE_URL}/123/", headers={"X-Token": "OK"},
                          params={"token": TestReportAPI.CORRECT_TOKEN})
        assert response.status_code == 202

    def test_get_report_endpoint_success(self):
        from api.api_v1.endpoints import report
        from fastapi import Response
        self.patch(
            report,
            "FileResponse",
            MagicMock(return_value=Response(content=b"PDF", media_type="application/pdf"))
        )

        self.patch(
            report.os.path,
            "exists",
            MagicMock(return_value=True)
        )
        response =  self.client.get(f"{TestReportAPI.BASE_URL}/123/", headers={"X-Token": "OK"},
                          params={"token": TestReportAPI.CORRECT_TOKEN})
        assert response.status_code == 200



    def test_generate_irrigation_report_success(self):
        from api.api_v1.endpoints import report

        mock_bg_task = self.patch(report, "process_irrigation_fertilization_data")
        params = {
            "token": TestReportAPI.CORRECT_TOKEN,
            # Farm Calendar ids are UUIDs; anything else is refused before the report is queued.
            "irrigation_id": "0b6f3a3e-2a4c-4f7e-9b1a-0d5c1b9e7f10",
            "from_date": "2023-01-01",
            "to_date": "2023-01-31",
            "parcel_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6"
        }

        response = self.client.post(
            f"{TestReportAPI.BASE_URL}/irrigation-report/",
            headers={"X-Token": "OK"},
            params=params
        )

        assert response.status_code == 200
        response_json = response.json()
        assert "uuid" in response_json
        assert len(response_json["uuid"]) == 36

        mock_bg_task.assert_called_once()

        args, kwargs = mock_bg_task.call_args
        assert "123/" in kwargs['pdf_file_name']

    def test_generate_irrigation_report_with_file_upload(self):
        from api.api_v1.endpoints import report
        mock_bg_task = self.patch(report, "process_irrigation_fertilization_data")

        file_content = b'{"some": "json_data"}'
        files = {
            'data': ('test_data.json', file_content, 'application/json')
        }

        response = self.client.post(
            f"{TestReportAPI.BASE_URL}/irrigation-report/",
            headers={"X-Token": "OK"},
            params={"token": TestReportAPI.CORRECT_TOKEN},
            files=files
        )

        assert response.status_code == 200
        mock_bg_task.assert_called_once()

        _, kwargs = mock_bg_task.call_args
        assert kwargs['data'] == file_content

    # --- Input checks before a report is queued ---

    PARCEL_ID = "3fa85f64-5717-4562-b3fc-2c963f66afa6"
    OPERATION_ID = "0b6f3a3e-2a4c-4f7e-9b1a-0d5c1b9e7f10"

    def test_generate_irrigation_report_rejects_from_after_to(self):
        from api.api_v1.endpoints import report
        mock_bg_task = self.patch(report, "process_irrigation_fertilization_data")

        response = self.client.post(
            f"{TestReportAPI.BASE_URL}/irrigation-report/",
            headers={"X-Token": "OK"},
            params={"token": TestReportAPI.CORRECT_TOKEN, "from_date": "2026-12-05", "to_date": "2026-12-04"},
        )

        assert response.status_code == 422
        assert "from_date (2026-12-05) must be on or before to_date (2026-12-04)" in response.json()["detail"]
        mock_bg_task.assert_not_called()

    def test_generate_irrigation_report_accepts_one_day(self):
        from api.api_v1.endpoints import report
        mock_bg_task = self.patch(report, "process_irrigation_fertilization_data")

        response = self.client.post(
            f"{TestReportAPI.BASE_URL}/irrigation-report/",
            headers={"X-Token": "OK"},
            params={"token": TestReportAPI.CORRECT_TOKEN, "from_date": "2026-12-04", "to_date": "2026-12-04",
                    "parcel_id": TestReportAPI.PARCEL_ID},
        )

        assert response.status_code == 200
        mock_bg_task.assert_called_once()

    def test_generate_reports_reject_malformed_ids(self):
        from api.api_v1.endpoints import report
        self.patch(report, "process_irrigation_fertilization_data")
        self.patch(report, "process_farm_calendar_data")
        self.patch(report, "process_animal_data")
        self.patch(report, "process_field_notebook_data")
        cases = [
            ("irrigation-report", "irrigation_id"),
            ("irrigation-report", "parcel_id"),
            ("fertilization-report", "fertilization_id"),
            ("pesticides-report", "pesticide_id"),
            ("compost-report", "operation_id"),
            ("animal-report", "farm_animal_id"),
            ("animal-report", "parcel_id"),
            ("field-notebook", "parcel_id"),
        ]
        for path, name in cases:
            response = self.client.post(
                f"{TestReportAPI.BASE_URL}/{path}/",
                headers={"X-Token": "OK"},
                params={"token": TestReportAPI.CORRECT_TOKEN, name: "../../Farm"},
            )
            assert response.status_code == 422, (path, name, response.status_code)
            assert f"{name} is not a valid Farm Calendar id" in response.json()["detail"], (path, name)

    def test_generate_animal_report_filters_by_parcel_and_dates(self):
        from api.api_v1.endpoints import report
        mock_bg_task = self.patch(report, "process_animal_data")

        response = self.client.post(
            f"{TestReportAPI.BASE_URL}/animal-report/",
            headers={"X-Token": "OK"},
            params={"token": TestReportAPI.CORRECT_TOKEN, "parcel_id": TestReportAPI.PARCEL_ID,
                    "from_date": "2026-11-01", "to_date": "2026-12-04"},
        )

        assert response.status_code == 200
        _, kwargs = mock_bg_task.call_args
        assert kwargs["params"] == {"parcel": TestReportAPI.PARCEL_ID}
        assert str(kwargs["from_date"]) == "2026-11-01"
        assert str(kwargs["to_date"]) == "2026-12-04"
        assert kwargs["farm_animal_id"] is None

    # --- Failures made in the background are reported on GET ---

    def _use_temp_pdf_directory(self):
        import tempfile
        from core import settings
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.patch(settings, "PDF_DIRECTORY", f"{tmp.name}/")
        return tmp.name

    def _generate_and_fetch(self, failing_task):
        from api.api_v1.endpoints import report
        self.patch(report, "process_irrigation_fertilization_data", failing_task)
        response = self.client.post(
            f"{TestReportAPI.BASE_URL}/irrigation-report/",
            headers={"X-Token": "OK"},
            params={"token": TestReportAPI.CORRECT_TOKEN, "irrigation_id": TestReportAPI.OPERATION_ID},
        )
        assert response.status_code == 200
        return self.client.get(
            f"{TestReportAPI.BASE_URL}/{response.json()['uuid']}/",
            headers={"X-Token": "OK"},
            params={"token": TestReportAPI.CORRECT_TOKEN},
        )

    def test_get_report_returns_reason_of_failure(self):
        self._use_temp_pdf_directory()
        reason = f"Couldn't read irrigation operation {TestReportAPI.OPERATION_ID} from Farm Calendar; it may have been deleted."

        response = self._generate_and_fetch(MagicMock(side_effect=HTTPException(status_code=422, detail=reason)))

        assert response.status_code == 422
        assert response.json()["detail"] == reason

    def test_get_report_hides_unexpected_errors(self):
        self._use_temp_pdf_directory()

        response = self._generate_and_fetch(MagicMock(side_effect=ValueError("secret internals")))

        assert response.status_code == 500
        assert "secret internals" not in response.json()["detail"]
        assert "unexpected error" in response.json()["detail"]

    def test_get_report_still_in_progress_without_failure(self):
        self._use_temp_pdf_directory()

        response = self._generate_and_fetch(MagicMock())

        assert response.status_code == 202
