import datetime
import os
import tempfile
from unittest import TestCase
from unittest.mock import patch

from .test_reports_endpoints import REQUIRED_ENV_VARS

UTC = datetime.timezone.utc


def _parcel_context():
    from utils.report_context import ParcelContext

    # No boundary and no point: the reports leave the map out, so nothing is fetched from OpenStreetMap.
    return ParcelContext(
        parcel_id="p1", identifier="PU-03 Piana wheat field", area_m2=43179.72, land_use="Arable",
        farm_name="Tre Terre Farm", place="Manduria, Puglia, Italy", country="Italy", country_code="it",
        crops=[{"name": "Durum wheat", "cropSpecies": {"name": "Durum wheat", "variety": "Svevo"},
                "growth_stage": "BBCH 99"}],
    )


def _op(kind: str, start: str, value: float, unit: str, **extra) -> dict:
    return {"@type": kind, "@id": f"urn:farmcalendar:{kind}:{start}", "title": f"{kind} on {start[:10]}",
            "hasStartDatetime": start, "hasEndDatetime": start.replace("06:30", "09:30"),
            "responsibleAgent": "Contractor", "hasAppliedAmount": {"unit": unit, "numericValue": value},
            "operatedOn": {"@id": "urn:farmcalendar:Parcel:p1"}, **extra}


class TestReportFormats(TestCase):
    """The numbers, dates and units the reports print."""

    def setUp(self):
        for k, v in REQUIRED_ENV_VARS.items():
            os.environ[k] = v

    def test_numbers_have_few_decimals(self):
        from utils.report_style import number

        assert number(12950.4) == "12,950"
        assert number(377.7) == "377.7"
        assert number(13.0) == "13"
        assert number(0.15) == "0.15"
        assert number(4.0, 2, trim=False) == "4.00"
        assert number(None) == "—"

    def test_per_hectare_amounts_get_a_field_total(self):
        from utils.report_style import field_total, unit_text, per_hectare, water_m3

        assert field_total(3, "l/ha", 4.318) == "13 l"
        assert field_total(250, "m3/hectare", 4.105) == "1,026 m³"
        assert field_total(6, "m3", 4.1) is None
        # One rule for irrigation water in the irrigation report and the field notebook: 25 mm on 4.3179 ha.
        per_ha, whole = water_m3(25, "mm", 4.3179)
        assert (per_ha, round(whole, 3)) == (250, 1079.475)
        assert round(water_m3(250, "m³/ha", 4.3179)[1], 3) == 1079.475
        per_ha, whole = water_m3(1079.475, "m³", 4.3179)
        assert (round(per_ha, 6), whole) == (250, 1079.475)
        assert water_m3(3, "l/ha", 4.3179) == (None, None)
        assert unit_text("m3/hectare") == "m³/ha"
        assert per_hectare("kg/ha") and not per_hectare("kg")

    def test_counts_use_the_singular_for_one(self):
        from utils.report_style import count

        assert count(1, "irrigation") == "1 irrigation"
        assert count(3, "irrigation") == "3 irrigations"
        assert count(0, "observation") == "0 observations"
        assert count(1, "activity", "activities") == "1 activity"
        assert count(2, "activity", "activities") == "2 activities"

    def test_registry_texts_are_tidied(self):
        from utils.report_style import tidy_registry_text

        assert tidy_registry_text("GLYPHOSATE") == "Glyphosate"
        assert tidy_registry_text("All. 1.2.1.17 - Urea") == "Urea"
        assert tidy_registry_text("n/d") == ""

    def test_spans_and_local_times(self):
        from utils.report_style import LocalTime, span

        rome = LocalTime("it", "Italy")
        start = rome(datetime.datetime(2026, 4, 10, 6, 30, tzinfo=UTC))
        end = rome(datetime.datetime(2026, 4, 10, 9, 30, tzinfo=UTC))
        assert span(start, end, with_times=True) == "10 Apr 2026\n08:30–11:30"
        assert rome.label == "local time in Italy"
        assert LocalTime(None).label == "UTC"
        two_days = (datetime.datetime(2025, 12, 2, tzinfo=UTC), datetime.datetime(2025, 12, 3, tzinfo=UTC))
        assert span(*two_days) == "2–3 Dec 2025"

    def test_durations_are_given_to_the_minute(self):
        from utils.report_style import DASH, duration_text

        assert duration_text(45 * 60) == "45 min"
        assert duration_text(3 * 3600) == "3 h"
        assert duration_text(2.5 * 3600 + 20) == "2 h 30 min"
        assert duration_text(1234 * 3600) == "1,234 h"
        assert duration_text(None) == DASH

    def test_an_irrigation_report_counts_the_hours_irrigated(self):
        from schemas import IrrigationOperation
        from utils import irrig_fert_pest_report as irr

        # 06:30-09:30 three times, and once without an end time.
        ops = [IrrigationOperation.model_validate(_op("IrrigationOperation", f"2026-0{m}-12T06:30:00Z", 250, "m3/hectare"))
               for m in (5, 6, 7)]
        no_end = IrrigationOperation.model_validate({**_op("IrrigationOperation", "2026-08-12T06:30:00Z", 250, "m3/hectare"),
                                                     "hasEndDatetime": None})
        with patch.object(irr, "load_parcel", lambda *a, **k: _parcel_context()), \
                patch.object(irr, "Names", lambda token: None):
            report = irr._operations_report(ops, "irrigation", "t", None, "p1", False)
            tiles, _ = irr._irrigation_tiles(report)
            assert ("Time irrigated", "9 h", "average 3 h") in tiles
            assert not [t for t in tiles if t[0] == "Per irrigation"]  # its average is in the Totals table
            assert irr._record_row(report, report.operations[0])[0].endswith("\n3 h")

            report = irr._operations_report(ops + [no_end], "irrigation", "t", None, "p1", False)
            assert ("Time irrigated", "9 h", "3 of 4 with an end time") in irr._irrigation_tiles(report)[0]

            single = irr._operations_report(ops[:1], "irrigation", "t", None, "p1", True)
            date_tile = irr._single_record_tiles(single)[0]
            assert date_tile[0] == "Date" and date_tile[2].endswith(" · 3 h"), date_tile


class TestReportLayouts(TestCase):
    """Every report kind is drawn from sample records, with Farm Calendar and the map services left out."""

    def setUp(self):
        for k, v in REQUIRED_ENV_VARS.items():
            os.environ[k] = v
        from utils import report_context

        patcher = patch.object(report_context.Names, "_record", lambda self, key, ref: {})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _save(self, pdf) -> int:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "r.pdf")
            pdf.output(path)
            with open(path, "rb") as f:
                assert f.read(5) == b"%PDF-"
        return pdf.pages_count

    def test_field_notebook(self):
        from schemas import CropProtectionOperation, FertilizationOperation, IrrigationOperation, QualityCertification
        from utils import field_notebook_report as fn

        notebook = fn.FieldNotebook(
            parcel_id="p1",
            pesticide_ops=[CropProtectionOperation.model_validate(_op("CropProtectionOperation", "2026-04-10T06:30:00Z", 1, "l/ha"))],
            fertilization_ops=[FertilizationOperation.model_validate(_op("FertilizationOperation", "2026-02-20T06:30:00Z", 200, "kg/ha", hasApplicationMethod="Broadcast"))],
            irrigation_ops=[IrrigationOperation.model_validate(_op("IrrigationOperation", "2026-05-12T06:30:00Z", 250, "m3/hectare", usesIrrigationSystem="drip"))],
            season_records={
                "start": [{"title": "Start", "hasStartDatetime": "2025-11-14T06:30:00Z", "cultivationSeason": "2025-2026"}],
                "planting": [{"title": "Sowing", "hasStartDatetime": "2025-12-02T06:30:00Z", "plantingFrom": "Seed",
                              "hasAppliedAmount": {"numericValue": 220, "unit": "kg/ha"}}],
                "harvest": [{"title": "Harvest", "hasStartDatetime": "2026-06-15T06:30:00Z",
                             "productionAmount": {"hasValue": 18.57, "unit": "t"}}],
                "end": [{"title": "End", "hasStartDatetime": "2026-06-30T06:30:00Z"}],
            },
            certification=QualityCertification(cert_type="GLOBALG.A.P.", cert_issue_date="2026-03-01"),
        )
        pdf = fn.create_field_notebook_pdf(notebook, token="t", parcel=_parcel_context())
        assert self._save(pdf) >= 2

    def test_irrigation_report_for_one_parcel_and_for_all(self):
        from schemas import IrrigationOperation
        from utils import irrig_fert_pest_report as irr

        ops = [IrrigationOperation.model_validate(_op("IrrigationOperation", f"2026-0{m}-12T06:30:00Z", 250 + m, "m3/hectare", usesIrrigationSystem="drip"))
               for m in (5, 6, 7)]
        with patch.object(irr, "load_parcel", lambda *a, **k: _parcel_context()):
            assert self._save(irr.create_pdf_from_operations(ops, "t", parcel_id="p1")) >= 1
            assert self._save(irr.create_pdf_from_operations(ops[:1], "t", parcel_id="p1", single_record=True)) == 1
        with patch.object(irr, "load_parcel", lambda *a, **k: None):
            ops[1].operatedOn = {"@id": "urn:farmcalendar:Parcel:p2"}
            assert self._save(irr.create_pdf_from_operations(ops, "t")) >= 1

    def test_compost_report(self):
        from utils import farm_calendar_report as fcr

        data = fcr.FarmCalendarData(
            activity_type_info=None,
            observations=[{"@type": "Observation", "title": "Pile temperature", "observedProperty": "Temperature",
                           "phenomenonTime": f"2026-0{m}-01T09:00:00Z", "hasResult": {"@type": "QuantityValue", "unit": "°C", "hasValue": str(70 - m * 5)}}
                          for m in (2, 3, 4)],
            farm_activities=[{"@type": "CompostOperation", "@id": "urn:farmcalendar:CompostOperation:c1",
                              "title": "Compost pile", "hasStartDatetime": "2026-01-14T06:30:00Z",
                              "hasEndDatetime": "2026-06-30T06:30:00Z",
                              "isOperatedOn": {"@id": "urn:farmcalendar:CompostPile:Pile A"}}],
            materials=[{"@type": "AddRawMaterialOperation", "@id": "urn:farmcalendar:AddRawMaterialOperation:m1",
                        "title": "Raw materials", "hasStartDatetime": "2026-01-14T06:30:00Z",
                        "hasCompostMaterial": [{"@type": "CompostMaterial", "typeName": "Olive pomace",
                                                "quantityValue": {"@type": "QuantityValue", "unit": "t", "numericValue": 8}}]},
                       {"@type": "CompostTurningOperation", "@id": "urn:farmcalendar:CompostTurningOperation:t1",
                        "title": "Turning", "hasStartDatetime": "2026-02-02T06:30:00Z"}],
        )
        with patch.object(fcr, "load_parcel", lambda *a, **k: _parcel_context()):
            assert self._save(fcr.create_farm_calendar_pdf(data, "t", "p1")) >= 1

    def test_compost_report_reads_a_sparse_upload_with_naive_times(self):
        from utils import farm_calendar_report as fcr

        graph = [{"@type": "CompostOperation", "@id": "urn:farmcalendar:CompostOperation:c1", "title": "Pile",
                  "details": None, "hasStartDatetime": "2026-01-14T06:30:00", "hasEndDatetime": "2026-06-30T06:30:00",
                  "isOperatedOn": {"@id": "urn:farmcalendar:CompostPile:Pile A"},
                  "hasNestedOperation": [
                      {"@type": "CompostTurningOperation", "@id": "urn:x:t2", "title": "Second turning",
                       "hasStartDatetime": "2026-03-02T06:30:00"},
                      {"@type": "CompostTurningOperation", "@id": "urn:x:t1", "title": "First turning",
                       "hasStartDatetime": "2026-02-02T06:30:00"}]},
                 {"@type": "CompostOperation", "@id": "urn:farmcalendar:CompostOperation:c2", "title": "Bare pile",
                  "hasStartDatetime": "2026-01-14T06:30:00Z", "hasMeasurement": None}]
        obs, materials = fcr.uploaded_compost_records(graph)
        assert obs == [] and [m["@id"] for m in materials] == ["urn:x:t2", "urn:x:t1"]
        data = fcr.FarmCalendarData(activity_type_info=None, observations=obs, farm_activities=graph, materials=materials)
        assert data.operations[0].details is None
        assert data.operations[0].hasStartDatetime.tzinfo is not None  # naive times are read as UTC
        assert data.operations[0].hasMeasurement == [] and data.operations[1].hasMeasurement is None
        with patch.object(fcr, "load_parcel", lambda *a, **k: _parcel_context()):
            report = fcr._compost_report(data, "t", "p1") if hasattr(fcr, "_compost_report") else None
            assert self._save(fcr.create_farm_calendar_pdf(data, "t", "p1")) >= 1
        if report is not None:
            assert [t.id for t in report.turned] == ["urn:x:t1", "urn:x:t2"]

    def test_naive_times_in_uploaded_records_are_read_as_utc(self):
        from datetime import timezone
        from schemas.animals import AnimalActivity
        from schemas.irrigation import IrrigationOperation

        op = IrrigationOperation.model_validate({"@type": "IrrigationOperation", "@id": "urn:x:i1",
                                                 "hasStartDatetime": "2026-05-02T10:00:00",
                                                 "hasAppliedAmount": {"unit": "mm", "numericValue": 10}})
        assert op.hasStartDatetime.tzinfo == timezone.utc
        milk = AnimalActivity.model_validate({"@type": "AnimalLactatingActivity", "@id": "urn:x:m1",
                                              "hasStartDatetime": "2026-09-05T05:00:00", "hasEndDatetime": "2026-09-05T06:00:00+02:00"})
        assert milk.hasStartDatetime.tzinfo == timezone.utc
        assert milk.hasEndDatetime.utcoffset().total_seconds() == 7200  # a zone that was sent is kept

    def test_animal_report_reads_milk_values_sent_as_numbers(self):
        from schemas.animals import Animal, AnimalActivity
        from utils import animals_report as anr

        cow = Animal.model_validate({"@id": "urn:farmcalendar:FarmAnimal:a1", "name": "Bella", "sex": 1,
                                     "species": "Cattle", "breed": "Holstein-Friesian", "status": 1,
                                     "birthdate": "2024-07-13T00:00:00Z",
                                     "hasAgriParcel": {"@id": "urn:farmcalendar:Parcel:p1"}})
        milk = [AnimalActivity.model_validate({
            "@type": "AnimalLactatingActivity", "@id": f"urn:farmcalendar:AnimalLactatingActivity:m{m}",
            "is_lactating": True, "title": "Milk record", "hasStartDatetime": f"2026-{m:02d}-05T05:00:00Z",
            "hasDaysInMilk": "140.00", "hasLactationNumber": "1.00",
            "hasMilkYield": {"unit": "kg/day", "hasValue": 30.1}, "hasFat": {"unit": "%", "hasValue": 4.0}})
            for m in (9, 10, 11)]
        assert milk[0].hasMilkYield.hasValue == 30.1
        with patch.object(anr, "load_parcel", lambda *a, **k: _parcel_context()):
            assert self._save(anr.create_pdf_from_animals([cow], "t", {cow.id: milk})) >= 1
            assert self._save(anr.create_pdf_from_animals([cow, cow.model_copy(update={"id": "urn:x:a2", "name": "Tess"})],
                                                          "t", {cow.id: milk})) >= 1
