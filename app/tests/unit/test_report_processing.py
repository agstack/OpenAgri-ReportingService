import datetime
import os
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from .test_reports_endpoints import REQUIRED_ENV_VARS

PARCEL = "3fa85f64-5717-4562-b3fc-2c963f66afa6"
OTHER_PARCEL = "9c0d3f1e-4b5a-4c6d-8e7f-a1b2c3d4e5f6"
ANIMAL = "0b6f3a3e-2a4c-4f7e-9b1a-0d5c1b9e7f10"
OTHER_ANIMAL = "5d4c3b2a-1f0e-4d9c-8b7a-6f5e4d3c2b1a"


def _animal(animal_id: str, parcel_id: str) -> dict:
    return {
        "@id": f"urn:farmcalendar:FarmAnimal:{animal_id}",
        "name": f"Animal {animal_id[:4]}",
        "hasAgriParcel": {"@id": f"urn:farmcalendar:FarmParcel:{parcel_id}"},
        "sex": 1,
        "species": "Sheep",
        "birthdate": "2024-03-01T00:00:00Z",
        "status": 1,
        "dateCreated": "2024-03-02T00:00:00Z",
    }


class TestReportProcessing(TestCase):
    """Report jobs that run in the background, with Farm Calendar replaced by fakes."""

    def setUp(self):
        for k, v in REQUIRED_ENV_VARS.items():
            os.environ[k] = v

    def patch(self, obj, attr, value=None):
        patcher = patch.object(obj, attr, MagicMock() if value is None else value)
        self.addCleanup(patcher.stop)
        return patcher.start()

    # --- Report periods include the To date ---

    def test_dates_filters_include_the_whole_to_day(self):
        from utils import decode_dates_filters

        params = {}
        decode_dates_filters(
            params, datetime.date(2026, 12, 1), datetime.date(2026, 12, 4)
        )

        assert params == {
            "fromDate": "2026-12-01",
            "toDate": "2026-12-04T23:59:59.999999",
        }

    # --- Animal report: parcel and dates in every branch ---

    def _run_animal_report(self, responses: dict, **kwargs):
        """Runs process_animal_data; `responses` maps a URL ending to what Farm Calendar returns."""
        from utils import animals_report

        calls = []

        def fake_get(url, token=None, params=None):
            calls.append((url, dict(params or {})))
            for ending, result in responses.items():
                if url.endswith(ending):
                    return result
            return []

        self.patch(animals_report, "make_get_request", fake_get)
        create_pdf = self.patch(animals_report, "create_pdf_from_animals")
        self.patch(animals_report, "notify_stress_test_callback")
        self.patch(animals_report.os, "makedirs")
        animals_report.process_animal_data(token="t", pdf_file_name="u/r", **kwargs)
        return calls, create_pdf

    def test_animal_list_is_limited_to_the_parcel(self):
        calls, create_pdf = self._run_animal_report(
            # Even if Farm Calendar returned an animal from another parcel, it stays out.
            {
                "/FarmAnimals/": [
                    _animal(ANIMAL, PARCEL),
                    _animal(OTHER_ANIMAL, OTHER_PARCEL),
                ]
            },
            params={"parcel": PARCEL},
            from_date=datetime.date(2026, 11, 1),
            to_date=datetime.date(2026, 12, 4),
        )

        list_call = next(c for c in calls if c[0].endswith("/FarmAnimals/"))
        assert list_call[1]["parcel"] == PARCEL
        animals = create_pdf.call_args.args[0]
        assert [a.id.split(":")[-1] for a in animals] == [ANIMAL]
        activity_calls = [
            c
            for c in calls
            if "AnimalActivities" in c[0] or "AnimalLactatingActivities" in c[0]
        ]
        assert activity_calls, "activities were not fetched"
        for _, params in activity_calls:
            assert params["fromDate"] == "2026-11-01"
            assert params["toDate"] == "2026-12-04T23:59:59.999999"
            # The animal's own activities, or the herd's (no single animal) on the same parcel.
            assert params.get("animal") == ANIMAL or (
                "animal" not in params and params["parcel"] == PARCEL
            )
        assert any(
            "animal" not in params for _, params in activity_calls
        ), "the herd's activities on the parcel were not fetched"
        assert create_pdf.call_args.kwargs["from_date"] == datetime.date(2026, 11, 1)
        assert create_pdf.call_args.kwargs["to_date"] == datetime.date(2026, 12, 4)

    def test_one_animal_uses_the_dates(self):
        calls, create_pdf = self._run_animal_report(
            {f"/FarmAnimals/{ANIMAL}/": _animal(ANIMAL, PARCEL)},
            params={"parcel": PARCEL},
            farm_animal_id=ANIMAL,
            from_date=datetime.date(2026, 11, 1),
            to_date=datetime.date(2026, 12, 4),
        )

        assert len(create_pdf.call_args.args[0]) == 1
        activity_calls = [c for c in calls if "Activities" in c[0]]
        assert activity_calls and all(
            p["toDate"] == "2026-12-04T23:59:59.999999" for _, p in activity_calls
        )

    def test_one_animal_on_another_parcel_fails_with_reason(self):
        with self.assertRaises(HTTPException) as ctx:
            self._run_animal_report(
                {f"/FarmAnimals/{ANIMAL}/": _animal(ANIMAL, OTHER_PARCEL)},
                params={"parcel": PARCEL},
                farm_animal_id=ANIMAL,
            )

        assert ctx.exception.status_code == 422
        assert (
            ctx.exception.detail == f"Farm animal {ANIMAL} is not on parcel {PARCEL}."
        )

    def test_missing_animal_fails_with_reason(self):
        with self.assertRaises(HTTPException) as ctx:
            self._run_animal_report(
                {f"/FarmAnimals/{ANIMAL}/": None}, farm_animal_id=ANIMAL
            )

        assert ctx.exception.status_code == 422
        assert "Couldn't read farm animal" in ctx.exception.detail

    # --- Irrigation report: a missing operation is a failure, not an empty PDF ---

    def test_missing_irrigation_operation_fails_with_reason(self):
        from utils import irrig_fert_pest_report

        self.patch(
            irrig_fert_pest_report, "make_get_request", MagicMock(return_value=None)
        )
        create_pdf = self.patch(irrig_fert_pest_report, "create_pdf_from_operations")

        with self.assertRaises(HTTPException) as ctx:
            irrig_fert_pest_report.process_irrigation_fertilization_data(
                data=None,
                token="t",
                pdf_file_name="u/r",
                operation_id=ANIMAL,
            )

        assert ctx.exception.status_code == 422
        assert ctx.exception.detail.startswith(
            f"Couldn't read irrigation operation {ANIMAL}"
        )
        create_pdf.assert_not_called()

    # --- Recording failures ---

    def test_failures_are_recorded_and_read_back(self):
        import tempfile
        from core import settings
        from utils import report_status

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.patch(settings, "PDF_DIRECTORY", f"{tmp.name}/")

        def failing(**_):
            raise HTTPException(
                status_code=400, detail="The uploaded file is not valid."
            )

        report_status.run_report(failing, pdf_file_name="user/one")
        report_status.run_report(MagicMock(), pdf_file_name="user/two")

        assert report_status.read_failure("user/one") == {
            "status_code": 422,
            "detail": "The uploaded file is not valid.",
        }
        assert report_status.read_failure("user/two") is None
