"""The compost report: one compost operation (pile) or several, with what was added, turned, watered and measured."""

import datetime
import datetime as dt
import itertools
import json
import logging
import os
from dataclasses import dataclass
from typing import Union

from fastapi import HTTPException

from core import settings
from schemas.compost import *
from utils import (
    decode_dates_filters,
    get_farm_operation_data,
    notify_stress_test_callback,
)
from utils.generate_aggregation_data import line_chart
from utils.json_handler import make_get_request
from utils.report_context import Names, farm_and_parcel, geolocator, load_parcel
from utils.report_style import (
    BLANK, CONTENT_WIDTH, DASH, LEFT, LocalTime, ReportPDF, amount, count, day, day_long, plain, span, unit_text,
)
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class FarmCalendarData:
    """Class to process and store connected farm calendar data."""

    def __init__(
        self,
        activity_type_info: str,
        observations: Union[dict, str, list],
        farm_activities: Union[dict, str, list],
        materials: Union[dict, str, list],
    ):
        self.activity_type = activity_type_info
        try:
            self.observations = [
                CropObservation.model_validate(obs) for obs in observations
            ]
            self.operations = [Operation.model_validate(act) for act in farm_activities]
            self.materials = [
                AddRawMaterialOperation.model_validate(mat) for mat in materials
            ]
        except Exception as e:
            logger.exception("Error parsing farm calendar data")
            raise HTTPException(
                status_code=400,
                detail=f"Reporting service failed during data validation. File is not correct JSON. {e}",
            ) from e


def _pile_name(operation) -> str:
    ref = (operation.isOperatedOn or {}).get("@id") if operation and operation.isOperatedOn else None
    return ref.split(":")[-1] if ref else ""


def _record_id(record) -> str:
    return (getattr(record, "id", None) or "").split(":")[-1]


def _number_or_none(value):
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None


@dataclass
class _CompostReport:
    """What every part of a compost report needs: the piles, their nested records in time order and the clock."""

    names: Names
    now: dt.datetime
    operations: list
    single: bool
    ctx: object
    clock: LocalTime
    pile_of: dict
    added: list
    turned: list
    watered: list
    work: list
    measured: list

    def local(self, value):
        """A time in the report's local time; None when there is none."""
        return self.clock(value) if value else None

    def when_of(self, record):
        """When a record happened, in local time: its start, else when it was observed."""
        return self.local(record.hasStartDatetime or getattr(record, "phenomenonTime", None))

    def pile_cell(self, record):
        """The pile a nested record belongs to, for the Pile column."""
        return plain(self.pile_of.get(_record_id(record), "")) or DASH

    def when_cell(self, record, with_times=True):
        """A record's date (and times), marked Planned when it is still to come."""
        text = span(self.when_of(record), self.local(record.hasEndDatetime), with_times=with_times)
        start = record.hasStartDatetime or getattr(record, "phenomenonTime", None)
        return text + ("\nPlanned" if start and start > self.now else "")


def _operation_parcel(operations, names: Names):
    """The parcel of the first compost operation, else of the first machine it uses; None when neither has one."""
    if not operations:
        return None
    first = operations[0]
    op_parcel = (first.hasAgriParcel or {}).get("@id") if first.hasAgriParcel else None
    if not op_parcel and first.usesAgriculturalMachinery:
        machine = names._record("machines", first.usesAgriculturalMachinery[0])
        op_parcel = (machine.get("hasAgriParcel") or {}).get("@id")
    return op_parcel


def _piles_of(operations) -> dict:
    """Which pile each nested record belongs to, for the Pile column when there are several."""
    pile_of = {}
    for op in operations:
        for ref in (op.hasNestedOperation or []) + (op.hasMeasurement or []):
            pile_of[(ref.get("@id") or "").split(":")[-1]] = _pile_name(op) or plain(op.title)
    return pile_of


def _compost_report(calendar_data: FarmCalendarData, token, parcel_id) -> _CompostReport:
    names = Names(token)
    now = dt.datetime.now(dt.timezone.utc)
    operations = sorted(calendar_data.operations,
                        key=lambda o: o.hasStartDatetime or dt.datetime.min.replace(tzinfo=dt.timezone.utc))
    op_parcel = _operation_parcel(operations, names)
    ctx = load_parcel(parcel_id or (op_parcel.split(":")[-1] if op_parcel else None), token, geolocator,
                      with_crops=False)
    clock = ctx.clock if ctx else LocalTime()

    def when_of(record):
        start = record.hasStartDatetime or getattr(record, "phenomenonTime", None)
        return clock(start) if start else None

    nested = calendar_data.materials
    added = sorted([m for m in nested if m.type == "AddRawMaterialOperation"], key=lambda r: when_of(r) or now)
    turned = [m for m in nested if m.type == "CompostTurningOperation"]
    watered = [m for m in nested if m.type == "IrrigationOperation"]
    work = sorted(turned + watered, key=lambda r: when_of(r) or now)
    measured = sorted(calendar_data.observations, key=lambda r: when_of(r) or now)
    return _CompostReport(names, now, operations, len(operations) == 1, ctx, clock, _piles_of(operations), added,
                          turned, watered, work, measured)


def _one_pile_title(pdf: ReportPDF, r: _CompostReport) -> None:
    clock, ctx = r.clock, r.ctx
    op = r.operations[0]
    pile = _pile_name(op)
    start, end = r.local(op.hasStartDatetime), r.local(op.hasEndDatetime)
    status = ""
    if end and end > r.now.astimezone(end.tzinfo):
        started = start and start <= r.now.astimezone(start.tzinfo)
        status = f" In progress, planned to finish on {day_long(end)}." if started else " Planned."
    lines = [f"{span(start, end)}.{status} Times are {clock.label}."]
    if op.details:
        lines.append(plain(op.details))
    pile_text = pile if "pile" in pile.lower() else f"Pile {pile}" if pile else ""
    subtitle = "  ·  ".join(p for p in (pile_text, ctx.subtitle if ctx else "") if p)
    pdf.title_block(plain(op.title) or "Compost pile", subtitle, lines)


def _title(pdf: ReportPDF, r: _CompostReport, calendar_data: FarmCalendarData) -> None:
    if r.single:
        _one_pile_title(pdf, r)
        return
    operations = r.operations
    title = "Compost piles" if operations else (calendar_data.activity_type or "Compost")
    subtitle = r.ctx.subtitle if r.ctx else ""
    pdf.title_block(title, subtitle, [f"{len(operations)} compost operations. Times are {r.clock.label}."
                                      if operations else f"Times are {r.clock.label}."])


def _started_tile(r: _CompostReport) -> tuple:
    now = r.now
    op = r.operations[0]
    start = r.local(op.hasStartDatetime)
    days = (min(now, op.hasEndDatetime or now) - op.hasStartDatetime).days if op.hasStartDatetime else None
    running = days and days > 0 and (not op.hasEndDatetime or op.hasEndDatetime > now)
    return ("Started", day(start), f"{count(days, 'day')} ago" if running
            else (f"finished {day(r.local(op.hasEndDatetime))}" if op.hasEndDatetime else ""))


def _materials_tile(r: _CompostReport):
    """The amount added so far, in the unit used most; None when no amounts were recorded."""
    totals = {}
    additions_done = 0
    for m in r.added:
        if m.hasStartDatetime and m.hasStartDatetime > r.now:
            continue
        additions_done += 1
        for material in m.hasCompostMaterial or []:
            if material.quantityValue:
                unit = unit_text(material.quantityValue.unit)
                totals[unit] = totals.get(unit, 0) + (material.quantityValue.numericValue or 0)
    if not totals:
        return None
    main_unit = max(totals, key=lambda u: totals[u])
    return ("Materials added", amount(totals[main_unit], main_unit),
            f"in {additions_done} addition{'s' if additions_done != 1 else ''}"
            + (", other units too" if len(totals) > 1 else ""))


def _turnings_tile(r: _CompostReport) -> tuple:
    done_turns = [t for t in r.turned if not t.hasStartDatetime or t.hasStartDatetime <= r.now]
    upcoming = [t for t in r.turned if t.hasStartDatetime and t.hasStartDatetime > r.now]
    return ("Turnings", str(len(done_turns)),
            f"next {day(r.local(upcoming[0].hasStartDatetime))} (planned)" if upcoming else
            (f"last {day(r.when_of(done_turns[-1]))}" if done_turns else ""))


def _latest_measurement_tile(r: _CompostReport):
    latest = next((o for o in reversed(r.measured) if o.hasResult and o.hasResult.hasValue not in (None, "")), None)
    if not latest:
        return None
    return ("Latest measurement", f"{plain(latest.hasResult.hasValue)} {unit_text(latest.hasResult.unit)}".strip(),
            f"{plain(latest.observedProperty or latest.title)}, {day(r.when_of(latest))}")


def _key_figures(pdf: ReportPDF, r: _CompostReport) -> None:
    tiles = []
    if r.single:
        tiles.append(_started_tile(r))
    elif r.operations:
        tiles.append(("Piles", str(len(r.operations)), ""))
    materials = _materials_tile(r)
    if materials:
        tiles.append(materials)
    tiles.append(_turnings_tile(r))
    latest = _latest_measurement_tile(r)
    if latest:
        tiles.append(latest)
    pdf.key_figures(tiles)


def _at_a_glance(pdf: ReportPDF, r: _CompostReport) -> None:
    operations, when_of = r.operations, r.when_of
    lanes = [
        {"label": "Pile", "kind": "compost", "events": [],
         "band": (r.local(operations[0].hasStartDatetime),
                  r.local(operations[-1].hasEndDatetime or operations[-1].hasStartDatetime))
         if operations and operations[0].hasStartDatetime else None},
        {"label": "Materials added", "kind": "compost",
         "events": [{"when": when_of(m)} for m in r.added if when_of(m)]},
        {"label": "Turning", "kind": "season", "events": [{"when": when_of(t)} for t in r.turned if when_of(t)]},
        {"label": "Watering", "kind": "irrigation", "events": [{"when": when_of(w)} for w in r.watered if when_of(w)]},
        {"label": "Measurements", "kind": "observation",
         "events": [{"when": when_of(o)} for o in r.measured if when_of(o)]},
    ]
    if operations:
        pdf.timeline(lanes, title="The pile at a glance" if r.single else "At a glance")


def _measurement_chart(pdf: ReportPDF, r: _CompostReport) -> None:
    """A chart of the most measured property, when it has at least three readings."""
    series = {}
    for o in r.measured:
        value = _number_or_none(o.hasResult.hasValue) if o.hasResult else None
        if value is not None and r.when_of(o):
            key = (plain(o.observedProperty or o.title), unit_text(o.hasResult.unit))
            series.setdefault(key, []).append((r.when_of(o), value))
    if series:
        (prop, unit), points = max(series.items(), key=lambda kv: len(kv[1]))
        if len(points) >= 3:
            pdf.heading(prop, needs=64)
            y = pdf.get_y()
            pdf.image(line_chart(points, unit), x=LEFT, y=y, w=CONTENT_WIDTH)
            pdf.set_y(y + 52 + 5)


def _piles(pdf: ReportPDF, r: _CompostReport) -> None:
    rows = [[f"**{plain(_pile_name(op)) or DASH}**", plain(op.title) + (f"\n{plain(op.details)}" if op.details else ""),
             span(r.local(op.hasStartDatetime), r.local(op.hasEndDatetime)), plain(op.responsibleAgent) or DASH]
            for op in r.operations]
    widths = (34, 74, 36, 34)
    pdf.section("Compost piles", "compost", count(len(rows), "pile"), needs=pdf.table_height(rows, widths) + 12)
    pdf.data_table(["Pile", "Operation", "Period", "Responsible"], rows, widths, ("LEFT", "LEFT", "LEFT", "LEFT"))


def _with_pile_column(headings: list, aligns: list, single: bool) -> None:
    """A table of several piles gets a Pile column after the date."""
    if not single:
        headings.insert(1, "Pile")
        aligns.insert(1, "LEFT")


def _material_cells(material) -> list:
    """The material's name and amount; dashes for an addition that names no material."""
    return [f"**{plain(material.typeName)}**" if material else DASH,
            amount(material.quantityValue.numericValue, material.quantityValue.unit)
            if material and material.quantityValue else DASH]


def _material_rows(r: _CompostReport, m) -> list:
    """The rows of one addition: one per material, the date and notes on the first."""
    rows = []
    materials = m.hasCompostMaterial or []
    for i, material in enumerate(materials or [None]):
        row = [r.when_cell(m, with_times=False) if i == 0 else BLANK]
        if not r.single:
            row.append(r.pile_cell(m) if i == 0 else BLANK)
        row += _material_cells(material)
        row += [("\n".join(p for p in (plain(m.title), plain(m.details)) if p) or DASH) if i == 0 else BLANK,
                (plain(m.responsibleAgent) or DASH) if i == 0 else BLANK]
        rows.append(row)
    return rows


def _materials(pdf: ReportPDF, r: _CompostReport) -> None:
    rows = [row for m in r.added for row in _material_rows(r, m)]
    widths = [26, 44, 24, 50, 34] if r.single else [24, 26, 36, 22, 40, 30]
    headings = ["Date", "Material", "Amount", "Notes", "Added by"]
    aligns = ["LEFT", "LEFT", "RIGHT", "LEFT", "LEFT"]
    _with_pile_column(headings, aligns, r.single)
    if r.operations or rows:
        pdf.section("Materials added", "compost", f"{len(r.added)} additions" if r.added else "",
                    needs=pdf.needs_for(rows, widths))
        if rows:
            pdf.data_table(headings, rows, widths, aligns)
        else:
            pdf.nothing("No materials were recorded as added.")


def _work_row(r: _CompostReport, w) -> list:
    what = "Watering" if w.type == "IrrigationOperation" else "Turning"
    quantity = DASH
    if w.type == "IrrigationOperation" and w.hasAppliedAmount:
        quantity = f"**{amount(w.hasAppliedAmount.numericValue, w.hasAppliedAmount.unit)}**"
    row = [r.when_cell(w)]
    if not r.single:
        row.append(r.pile_cell(w))
    row += [f"**{what}**" + (f"\n{plain(w.title)}" if w.title and not w.title.lower().startswith(what.lower()) else "")
            + (f"\n{plain(w.details)}" if w.details else ""),
            quantity, r.names.machines(w.usesAgriculturalMachinery) or DASH, plain(w.responsibleAgent) or DASH]
    return row


def _drop_empty_columns(rows: list, widths: list, headings: list, aligns: list, offset: int) -> None:
    """Leaves out Machinery, then Water, when nothing was recorded in them; their width goes to What happened."""
    for column in (3 + offset, 2 + offset):
        if rows and all(row[column] in (DASH, "") for row in rows):
            spare = widths[column]
            for row in rows:
                del row[column]
            del widths[column], headings[column], aligns[column]
            widths[1 + offset] += spare


def _turning_and_watering(pdf: ReportPDF, r: _CompostReport) -> None:
    rows = [_work_row(r, w) for w in r.work]
    widths = [26, 62, 22, 34, 34] if r.single else [24, 26, 52, 20, 28, 28]
    headings = ["Date and time", "What happened", "Water", "Machinery", "Done by"]
    aligns = ["LEFT", "LEFT", "RIGHT", "LEFT", "LEFT"]
    _with_pile_column(headings, aligns, r.single)
    _drop_empty_columns(rows, widths, headings, aligns, 0 if r.single else 1)
    if r.operations or rows:
        pdf.section("Turning and watering", "season", count(len(rows), "record") if rows else "",
                    needs=pdf.needs_for(rows, widths))
        if rows:
            pdf.data_table(headings, rows, widths, aligns)
        else:
            pdf.nothing("No turning or watering was recorded.")


def _measurement_row(r: _CompostReport, o) -> list:
    result = DASH
    if o.hasResult and o.hasResult.hasValue not in (None, ""):
        unit = unit_text(o.hasResult.unit)
        result = f"**{plain(o.hasResult.hasValue)}**" + ((" " if len(unit) <= 6 else "\n") + unit if unit else "")
    row = [r.when_cell(o)]
    if not r.single:
        row.append(r.pile_cell(o))
    notes = [plain(o.title)] if o.title and o.observedProperty and plain(o.title) != plain(o.observedProperty) else []
    if o.details:
        notes.append(plain(o.details))
    row += [plain(o.observedProperty or o.title) or DASH, result, "\n".join(notes) or DASH]
    return row


def _measurements(pdf: ReportPDF, r: _CompostReport) -> None:
    rows = [_measurement_row(r, o) for o in r.measured]
    widths = [26, 52, 30, 70] if r.single else [24, 26, 44, 26, 58]
    headings = ["Date and time", "Measured", "Result", "Notes"]
    aligns = ["LEFT", "LEFT", "LEFT", "LEFT"]
    _with_pile_column(headings, aligns, r.single)
    pdf.section("Measurements", "observation", count(len(rows), "measurement") if rows else "",
                needs=pdf.needs_for(rows, widths))
    if rows:
        pdf.data_table(headings, rows, widths, aligns)
    else:
        pdf.nothing("No measurements were recorded.")


def create_farm_calendar_pdf(
    calendar_data: FarmCalendarData, token: dict[str, str], parcel_id: str | None = None, report_id: str | None = None
) -> ReportPDF:
    """The compost report: one compost operation (pile) or several.

    With what was added, turned, watered and measured.
    """
    r = _compost_report(calendar_data, token, parcel_id)
    kind_title = ("Compost report" if r.operations or not calendar_data.activity_type
                  else f"{calendar_data.activity_type} report")
    pdf = ReportPDF(kind_title, report_id=report_id, created=r.clock.today())
    pdf.add_page()
    _title(pdf, r, calendar_data)
    _key_figures(pdf, r)
    _at_a_glance(pdf, r)
    _measurement_chart(pdf, r)
    if r.ctx:
        farm_and_parcel(pdf, r.ctx, heading="Where the pile is" if r.single else "Farm and parcel")
    if not r.single and r.operations:
        _piles(pdf, r)
    _materials(pdf, r)
    _turning_and_watering(pdf, r)
    _measurements(pdf, r)

    pdf.ln(3)
    pdf.paragraph("About this report: it lists what was recorded in OpenAgri's farm calendar for this compost. "
                  "Check the records with the people who did the work before relying on them.",
                  size=7.6, color=(80, 91, 102))
    return pdf


def process_farm_calendar_data(
    token: dict[str, str],
    pdf_file_name: str,
    calendar_activity_type: str = None,
    data=None,
    operation_id: str = None,
    from_date: datetime.date = None,
    to_date: datetime.date = None,
    parcel_id: str = None,
) -> None:
    """Process farm calendar data and generate PDF report."""
    try:
        if not data:
            if not settings.REPORTING_USING_GATEKEEPER:
                raise HTTPException(
                    status_code=400,
                    detail="Data file must be provided if gatekeeper is not used.",
                )
            params = {"format": "json", "activity_type": ""}
            urls = settings.REPORTING_FARMCALENDAR_URLS
            operation_url = f'{settings.REPORTING_FARMCALENDAR_BASE_URL}{urls["operations"]}'
            obs_url = f'{settings.REPORTING_FARMCALENDAR_BASE_URL}{urls["observations"]}'

            observations = []
            materials = []
            operations = []

            # No operation ID we retrieve all data from this type)
            if not operation_id:
                # Check for generic response
                if calendar_activity_type:
                    if calendar_activity_type.strip() != "Compost Operation":
                        params["name"] = calendar_activity_type
                        farm_activity_type_info = make_get_request(
                            url=f'{settings.REPORTING_FARMCALENDAR_BASE_URL}{settings.REPORTING_FARMCALENDAR_URLS["activity_types"]}',
                            token=token,
                            params=params,
                        )

                        del params["name"]
                        if farm_activity_type_info:

                            params["activity_type"] = farm_activity_type_info[0][
                                "@id"
                            ].split(":")[3]
                            decode_dates_filters(params, from_date, to_date)
                            observations = make_get_request(
                                url=obs_url,
                                token=token,
                                params=params,
                            )
                    else:
                        if parcel_id:
                            params["parcel"] = parcel_id
                        operations = make_get_request(
                            url=operation_url,
                            token=token,
                            params=params,
                        )
                        if operations:
                            for o in operations:
                                id = o["@id"].split(":")[3]
                                decode_dates_filters(params, from_date, to_date)
                                get_farm_operation_data(
                                    id=id,
                                    materials=materials,
                                    params=params,
                                    observations=observations,
                                    token=token,
                                )

            else:
                operation_url = f"{operation_url}{operation_id}/"
                del params["activity_type"]
                logger.info("Delete act from params")
                operation_params = params.copy()
                operations = make_get_request(
                    url=operation_url,
                    token=token,
                    params=operation_params,
                )

                # Operations are not array it is only one element (ID used)
                if not operations:
                    raise HTTPException(
                        status_code=422,
                        detail=f"Couldn't read compost operation {operation_id} from Farm Calendar; "
                               "it may have been deleted.",
                    )
                operations = [operations]
                if operations:
                    if not calendar_activity_type:
                        id = operations[0]["activityType"]["@id"].split(":")[3]
                        if id:
                            farm_activity_type_info = make_get_request(
                                url=f'{settings.REPORTING_FARMCALENDAR_BASE_URL}{settings.REPORTING_FARMCALENDAR_URLS["activity_types"]}{id}/',
                                token=token,
                                params=params,
                            )
                            calendar_activity_type = farm_activity_type_info["name"]

                    # Filter Observations by date when operation ID is used
                    params_copy = params.copy()
                    decode_dates_filters(params_copy, from_date, to_date)
                    get_farm_operation_data(
                        id=operation_id,
                        materials=materials,
                        params=params_copy,
                        observations=observations,
                        token=token,
                    )

            calendar_data = FarmCalendarData(
                activity_type_info=calendar_activity_type,
                observations=observations,
                farm_activities=operations,
                materials=materials,
            )
        else:
            dt = json.loads(data)
            if dt:
                farm_act = dt.get("@graph", [])
                obs = [x.get("hasMeasurement") for x in farm_act]
                materials = [x.get("hasNestedOperation") for x in farm_act]

                obs = list(itertools.chain.from_iterable(obs)) if obs else []
                materials = (
                    list(itertools.chain.from_iterable(materials)) if obs else []
                )

                try:
                    obs = [o["hasMember"] for o in obs]
                    obs = list(itertools.chain.from_iterable(obs)) if obs else []
                except (KeyError, TypeError):
                    # If this occurs it means we use new data type (not old)
                    # if Except is not enter data used is using old format (old JSONLD example)
                    # This way it is backward compatible (logger.info should stay, because it is not error)
                    logger.info("Data is new format type, proceed as normal.")

                calendar_data = FarmCalendarData(
                    activity_type_info=calendar_activity_type,
                    observations=obs,
                    farm_activities=farm_act,
                    materials=materials,
                )
            else:
                calendar_data = FarmCalendarData(
                    activity_type_info=calendar_activity_type,
                    observations=[],
                    farm_activities=[],
                    materials=[],
                )

        pdf = create_farm_calendar_pdf(calendar_data, token, parcel_id, report_id=pdf_file_name.split("/")[-1])
        pdf_dir = f"{settings.PDF_DIRECTORY}{pdf_file_name}"
        os.makedirs(os.path.dirname(f"{pdf_dir}.pdf"), exist_ok=True)
        pdf.output(f"{pdf_dir}.pdf")
        notify_stress_test_callback(pdf_file_name)

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=400, detail=f"Error processing farm calendar data: {str(e)}"
        ) from e
