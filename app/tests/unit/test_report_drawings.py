"""
The parts the four report drawers are built from, and every report kind drawn from full and from sparse records.

The parts are tested on their own: the key-figure tiles, the crop season's band and marks, the columns a table
leaves out or adds, and the units in the milk table's headings. The drawings check that each kind of report, for one
record or many, with or without its parcel, comes out as a PDF. Farm Calendar, the geocoder and the map services
are left out.
"""
import datetime
import os
from unittest import TestCase
from unittest.mock import patch

from .test_reports_endpoints import REQUIRED_ENV_VARS

UTC = datetime.timezone.utc


def _parcel(**extra):
    from utils.report_context import ParcelContext

    values = dict(parcel_id="p1", identifier="PU-03 Piana wheat field", area_m2=43179.72, farm_name="Tre Terre Farm",
                  place="Manduria, Puglia, Italy", country="Italy", country_code="it",
                  crops=[{"name": "Durum wheat", "cropSpecies": {"variety": "Svevo"}}])
    values.update(extra)
    return ParcelContext(**values)


def _operation(kind, start, value, unit, **extra):
    return {"@type": kind, "@id": f"urn:farmcalendar:{kind}:{start}", "title": f"{kind} on {start[:10]}",
            "hasStartDatetime": start, "responsibleAgent": "Contractor",
            "hasAppliedAmount": {"unit": unit, "numericValue": value}, **extra}


def _season(kind, start, **extra):
    return {"kind": kind, "start": datetime.datetime.fromisoformat(start).replace(tzinfo=UTC), "end": None, "title": "",
            "details": "", "by": "", "crop": None, "area_m2": None, "applied": None, "produced": None,
            "planting_from": "", "season": "", **extra}


class ReportPartTests(TestCase):
    def setUp(self):
        for k, v in REQUIRED_ENV_VARS.items():
            os.environ[k] = v

    def test_harvest_tile_totals_one_unit_and_counts_mixed_units(self):
        from utils.field_notebook_report import _harvest_tile

        two = [_season("harvest", "2026-07-01T06:00:00", produced={"hasValue": 4, "unit": "t"}),
               _season("harvest", "2026-07-09T06:00:00", produced={"hasValue": "6", "unit": "t"})]
        label, value, sub = _harvest_tile(two, 2.0, [])
        assert (label, value) == ("Harvested", "10 t")
        assert sub.startswith("5 t/ha") and "2 harvests" in sub

        mixed = two[:1] + [_season("harvest", "2026-07-09T06:00:00", produced={"hasValue": 6, "unit": "kg"})]
        assert _harvest_tile(mixed, 2.0, []) == ("Harvests", "2", "see Crop season")
        assert _harvest_tile([], 2.0, ["one", "two"]) == ("Treatments", "2", "crop protection records")

    def test_sowing_tile_tells_sowing_from_planting(self):
        from utils.field_notebook_report import _sowing_tile

        seed = _season("planting", "2025-12-02T06:00:00", planting_from="Seed",
                       applied={"numericValue": 220, "unit": "kg/ha"})
        assert _sowing_tile([seed])[0] == "Sown"
        assert _sowing_tile([seed])[2] == "220 kg/ha"
        assert _sowing_tile([dict(seed, planting_from="Seedlings")])[0] == "Planted"
        assert _sowing_tile([]) == ("Sown", "Not recorded", "")

    def test_the_season_band_needs_a_start_and_an_end(self):
        from utils.field_notebook_report import _season_band, _season_markers

        start = _season("start", "2025-11-14T06:00:00")
        end = _season("end", "2026-06-30T06:00:00")
        assert _season_band([start, end]) == (start["start"], end["start"])
        assert _season_band([start]) is None

        marks = _season_markers([_season("planting", "2025-12-02T06:00:00"), _season("harvest", "2026-06-15T06:00:00")])
        assert [m["label"] for m in marks] == ["Sown 2 Dec", "Harvested 15 Jun"]

    def test_empty_machinery_and_water_columns_are_left_out(self):
        from utils.farm_calendar_report import _drop_empty_columns, _with_pile_column
        from utils.report_style import DASH

        rows = [["2 Feb", "**Turning**", DASH, DASH, "Giorgos"]]
        widths = [26, 62, 22, 34, 34]
        headings = ["Date and time", "What happened", "Water", "Machinery", "Done by"]
        aligns = ["LEFT", "LEFT", "RIGHT", "LEFT", "LEFT"]
        _drop_empty_columns(rows, widths, headings, aligns, offset=0)
        assert headings == ["Date and time", "What happened", "Done by"]
        assert widths == [26, 118, 34]
        assert rows == [["2 Feb", "**Turning**", "Giorgos"]]

        headings, aligns = ["Date", "Material"], ["LEFT", "LEFT"]
        _with_pile_column(headings, aligns, single=False)
        assert headings == ["Date", "Pile", "Material"]

    def test_milk_headings_take_the_units_recorded(self):
        from schemas.animals import AnimalActivity
        from utils.animals_report import _milk_headings

        recording = AnimalActivity.model_validate({
            "@type": "AnimalLactatingActivity", "is_lactating": True,
            "hasMilkYield": {"unit": "l/day", "hasValue": 22.5}, "hasRCS": {"unit": "x1000 cells/mL", "hasValue": 180}})
        headings = _milk_headings([(None, recording)], single=True)
        assert headings[3] == "Milk (l/day)"
        assert headings[4] == "Fat (%)"
        assert headings[6] == "Cells (x1000/mL)"
        assert _milk_headings([], single=False)[:2] == ["Date", "Animal"]

    def test_operations_are_read_with_the_schema_of_their_kind(self):
        from fastapi import HTTPException

        from schemas import CropProtectionOperation, FertilizationOperation
        from utils.irrig_fert_pest_report import parse_operations

        record = _operation("FertilizationOperation", "2026-02-20T06:30:00Z", 200, "kg/ha")
        assert isinstance(parse_operations([record], "fertilisation")[0], FertilizationOperation)
        assert isinstance(parse_operations([record], "protection")[0], CropProtectionOperation)
        with self.assertRaises(HTTPException) as refused:
            parse_operations([{"title": "no id"}], "irrigation")
        assert refused.exception.status_code == 400


class ReportDrawingTests(TestCase):
    def setUp(self):
        for k, v in REQUIRED_ENV_VARS.items():
            os.environ[k] = v
        from utils import report_context

        names = patch.object(report_context.Names, "_record", lambda self, key, ref: {})
        names.start()
        self.addCleanup(names.stop)

    def _pages(self, pdf) -> int:
        assert bytes(pdf.output())[:5] == b"%PDF-"
        return pdf.pages_count

    def test_each_operations_report_kind_for_one_parcel_all_parcels_and_one_record(self):
        from schemas import CropProtectionOperation, FertilizationOperation, IrrigationOperation
        from utils import irrig_fert_pest_report as irr

        records = {
            "irrigation": [IrrigationOperation.model_validate(_operation("IrrigationOperation", f"2026-0{m}-12T06:30:00Z", 250, "m3/hectare"))
                           for m in (5, 6, 7)],
            "fertilisation": [FertilizationOperation.model_validate(_operation("FertilizationOperation", f"2026-0{m}-20T06:30:00Z", 200, "kg/ha"))
                              for m in (2, 3)],
            "protection": [CropProtectionOperation.model_validate(_operation("CropProtectionOperation", "2026-04-10T06:30:00Z", 1, "l/ha"))],
        }
        for kind, ops in records.items():
            with patch.object(irr, "load_parcel", lambda *a, **k: _parcel()):
                assert self._pages(irr.create_pdf_from_operations(ops, "t", parcel_id="p1", kind=kind)) >= 1
                assert self._pages(irr.create_pdf_from_operations(ops[:1], "t", parcel_id="p1", kind=kind, single_record=True)) == 1
            with patch.object(irr, "load_parcel", lambda *a, **k: None):
                assert self._pages(irr.create_pdf_from_operations(ops, "t", kind=kind)) >= 1
                assert self._pages(irr.create_pdf_from_operations([], "t", kind=kind)) == 1

    def test_field_notebook_with_everything_with_nothing_and_without_its_parcel(self):
        from schemas import IrrigationOperation, QualityCertification
        from utils import field_notebook_report as fn

        full = fn.FieldNotebook(
            parcel_id="p1",
            irrigation_ops=[IrrigationOperation.model_validate(_operation("IrrigationOperation", "2026-05-12T06:30:00Z", 25, "mm"))],
            season_records={"start": [{"hasStartDatetime": "2025-11-14T06:30:00Z"}],
                            "end": [{"hasStartDatetime": "2026-06-30T06:30:00Z"}]},
            certification=QualityCertification(cert_type="GLOBALG.A.P.", cert_expiry_date="2027-03-01"))
        assert self._pages(fn.create_field_notebook_pdf(full, "t", parcel=_parcel())) >= 2
        assert self._pages(fn.create_field_notebook_pdf(fn.FieldNotebook(parcel_id="p1"), "t", parcel=_parcel(crops=[]))) >= 2
        assert fn.FieldNotebook().sections == fn.SECTIONS
        with patch.object(fn, "load_parcel", lambda *a, **k: None):
            only_irrigation = fn.FieldNotebook(parcel_id="p1", sections=frozenset({"irrigation"}))
            assert self._pages(fn.create_field_notebook_pdf(only_irrigation, "t")) >= 2

    def test_compost_report_for_one_pile_several_piles_and_no_operation(self):
        from utils import farm_calendar_report as fcr

        def pile(pid, name):
            return {"@type": "CompostOperation", "@id": f"urn:farmcalendar:CompostOperation:{pid}", "title": name,
                    "hasStartDatetime": "2026-01-14T06:30:00Z", "isOperatedOn": {"@id": f"urn:x:CompostPile:{name}"}}
        additions = [{"@type": "AddRawMaterialOperation", "@id": "urn:x:AddRawMaterialOperation:m1",
                      "hasStartDatetime": "2026-01-14T06:30:00Z",
                      "hasCompostMaterial": [{"@type": "CompostMaterial", "typeName": "Olive pomace",
                                              "quantityValue": {"@type": "QuantityValue", "unit": "t", "numericValue": 8}}]}]
        readings = [{"@type": "Observation", "observedProperty": "Temperature", "phenomenonTime": f"2026-0{m}-01T09:00:00Z",
                     "hasResult": {"@type": "QuantityValue", "unit": "°C", "hasValue": str(70 - m)}} for m in (2, 3, 4)]
        with patch.object(fcr, "load_parcel", lambda *a, **k: _parcel()):
            one = fcr.FarmCalendarData(None, readings, [pile("c1", "A")], additions)
            assert self._pages(fcr.create_farm_calendar_pdf(one, "t", "p1")) >= 1
            several = fcr.FarmCalendarData(None, [], [pile("c1", "A"), pile("c2", "B")], additions)
            assert self._pages(fcr.create_farm_calendar_pdf(several, "t", "p1")) >= 1
        with patch.object(fcr, "load_parcel", lambda *a, **k: None):
            assert self._pages(fcr.create_farm_calendar_pdf(fcr.FarmCalendarData("Pile check", readings, [], []), "t")) >= 1

    def test_animal_report_for_one_animal_and_a_herd(self):
        from schemas.animals import Animal, AnimalActivity
        from utils import animals_report as anr

        def animal(aid, name):
            return Animal.model_validate({"@id": f"urn:farmcalendar:FarmAnimal:{aid}", "name": name, "sex": 1,
                                          "species": "Cattle", "status": 1, "birthdate": "2024-07-13T00:00:00Z"})
        cow, heifer = animal("a1", "Bella"), animal("a2", "Tess")
        milk = [AnimalActivity.model_validate({"@type": "AnimalLactatingActivity", "@id": f"urn:x:AnimalLactatingActivity:m{m}",
                                               "is_lactating": True, "hasStartDatetime": f"2026-{m:02d}-05T05:00:00Z",
                                               "hasMilkYield": {"unit": "kg/day", "hasValue": 30}}) for m in (9, 10, 11)]
        herd = [AnimalActivity.model_validate({"@id": "urn:x:AnimalActivity:h1", "title": "Vet visit",
                                               "hasStartDatetime": "2026-03-03T08:00:00Z"})]
        with patch.object(anr, "load_parcel", lambda *a, **k: _parcel()):
            assert self._pages(anr.create_pdf_from_animals([cow], "t", {cow.id: milk}, {}, parcel_id="p1")) >= 1
            assert self._pages(anr.create_pdf_from_animals([cow, heifer], "t", {cow.id: milk}, {},
                                                           herd_activities=herd, parcel_id="p1")) >= 1
