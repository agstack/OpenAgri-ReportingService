"""The irrigation, fertilisation and crop protection reports: one parcel's, all parcels', or one record."""

import datetime as dt
import json
from dataclasses import dataclass
import logging
import os
from datetime import datetime
from typing import Optional, List

from fastapi import HTTPException

from core import settings
from schemas import IrrigationOperation, FertilizationOperation, CropProtectionOperation
from utils import decode_dates_filters, notify_stress_test_callback
from utils.generate_aggregation_data import bar_chart
from utils.json_handler import make_get_request
from utils.report_context import Names, farm_and_parcel, geolocator, irrigation_system_text, load_parcel, ref_id
from utils.report_style import (
    CONTENT_WIDTH, DASH, LEFT, LocalTime, ReportPDF, amount, day, duration_text, field_total, hectares_text, number,
    per_hectare, period_text, plain, span, unit_text,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

KINDS = {
    "irrigation": ("Irrigation report", "Irrigation record", "Irrigation", "irrigations"),
    "fertilisation": ("Fertilisation report", "Fertilisation record", "Fertiliser applications", "applications"),
    "protection": ("Crop protection report", "Crop protection record", "Crop protection treatments", "treatments"),
}


# Per report kind: the Farm Calendar list, the records' schema, and the kind's name in messages.
SOURCES = {
    "irrigation": ("irrigations", IrrigationOperation, "irrigation"),
    "fertilisation": ("fertilization", FertilizationOperation, "fertilisation"),
    "protection": ("pesticides", CropProtectionOperation, "crop protection"),
}


def parse_operations(
    data: dict,
    kind: str = "irrigation",
) -> Optional[
    List[IrrigationOperation | FertilizationOperation | CropProtectionOperation]
]:
    """Parse list of irrigation or fertilization operations from JSON data."""
    schema = SOURCES[kind][1]
    try:
        return [schema.model_validate(item) for item in data]
    except Exception as e:
        logger.exception("Error parsing irrigation/fertilization operations")
        raise HTTPException(
            status_code=400,
            detail=f"Reporting service failed during PDF generation. File is not correct JSON. {e}",
        ) from e


def _water_m3(value, unit, hectares) -> tuple[Optional[float], Optional[float]]:
    """(m³ per hectare, m³ on the whole field) for an irrigation amount, as far as the units allow."""
    if value is None or not unit:
        return None, None
    text = unit_text(unit)
    if text == "m³/ha":
        return value, value * hectares if hectares else None
    if text == "m³":
        return (value / hectares if hectares else None), value
    if text == "mm":
        return value * 10, value * 10 * hectares if hectares else None
    return None, None


def _seconds_irrigated(op) -> Optional[float]:
    """Seconds from an irrigation's start to its end; None without both, or when the end isn't after the start."""
    if not op.hasStartDatetime or not op.hasEndDatetime or op.hasEndDatetime <= op.hasStartDatetime:
        return None
    return (op.hasEndDatetime - op.hasStartDatetime).total_seconds()


def _parcel_area_ha(names: Names, ref) -> float:
    record = names._record("parcel", ref)
    try:
        return float(record.get("area") or 0) / 10000
    except (TypeError, ValueError):
        return 0.0


@dataclass
class _OperationsReport:
    """What every part of an operations report needs: the records, their parcel or parcels, the clock and the kind."""

    kind: str
    operations: list
    done: list
    names: Names
    now: dt.datetime
    ctx: Optional[object]
    clock: LocalTime
    one_parcel: bool
    op_parcels: set
    single_record: bool

    def clock_for(self, op) -> LocalTime:
        """The local time of an operation's parcel: the report's own, unless it covers several parcels."""
        if self.ctx or self.one_parcel or not getattr(op, "operatedOn", None):
            return self.clock
        return self.names.parcel_clock(op.operatedOn)

    def start_of(self, op):
        """When an operation started, in its parcel's local time; None when it has no start."""
        return self.clock_for(op)(op.hasStartDatetime) if op.hasStartDatetime else None

    def area_for(self, op) -> float:
        """The area in hectares of an operation's parcel; 0 when unknown."""
        if self.ctx:
            return self.ctx.hectares
        return _parcel_area_ha(self.names, op.operatedOn) if getattr(op, "operatedOn", None) else 0.0

    def product_of(self, op) -> tuple[str, str]:
        """(name, what it is) of the fertiliser or crop protection product an operation used."""
        if self.kind == "fertilisation":
            return self.names.product("fertilizers", op.usesFertilizer)
        return self.names.product("pest", op.usesPesticide)


def _operations_report(operations, kind, token, data_used, parcel_id, single_record) -> _OperationsReport:
    names = Names(token)
    now = dt.datetime.now(dt.timezone.utc)

    op_parcels = {ref_id(op.operatedOn) for op in operations if getattr(op, "operatedOn", None)}
    if not parcel_id and len(op_parcels) == 1:
        parcel_id = next(iter(op_parcels))
    ctx = load_parcel(parcel_id, token, geolocator, with_crops=True) if parcel_id and not data_used else None
    clock = ctx.clock if ctx else LocalTime()
    one_parcel = bool(ctx) or len(op_parcels) <= 1

    operations = sorted(operations,
                        key=lambda op: op.hasStartDatetime or dt.datetime.min.replace(tzinfo=dt.timezone.utc))
    done = [op for op in operations if not op.hasStartDatetime or op.hasStartDatetime <= now]
    return _OperationsReport(kind, operations, done, names, now, ctx, clock, one_parcel, op_parcels, single_record)


def _title(pdf: ReportPDF, r: _OperationsReport, from_date, to_date) -> None:
    first = r.start_of(r.operations[0]) if r.operations else None
    if r.single_record and first:
        lines = [f"{span(first, r.clock(r.operations[0].hasEndDatetime), with_times=True).replace(chr(10), ', ')}. "
                 f"Times are {r.clock.label}."]
    else:
        times = r.clock.label if r.one_parcel else "local time at each parcel"
        lines = [f"{period_text(from_date, to_date, today=r.clock.today())}. Times are {times}."]
    if r.ctx:
        pdf.title_block(r.ctx.title, r.ctx.subtitle, lines)
    else:
        parcels_text = f"{len(r.op_parcels)} parcels" if len(r.op_parcels) > 1 else ""
        pdf.title_block("All parcels" if len(r.op_parcels) != 1 else r.names.parcel(next(iter(r.op_parcels))),
                        parcels_text, lines)


def _single_record_tiles(r: _OperationsReport) -> list:
    tiles = []
    op = r.operations[0]
    value = op.hasAppliedAmount.numericValue if op.hasAppliedAmount else None
    unit = op.hasAppliedAmount.unit if op.hasAppliedAmount else None
    times = (span(r.start_of(op), r.clock_for(op)(op.hasEndDatetime), with_times=True).split("\n")[-1]
             if op.hasEndDatetime else "")
    if r.kind == "irrigation" and _seconds_irrigated(op) is not None:
        took = duration_text(_seconds_irrigated(op))
        times = f"{times} · {took}" if ":" in times else took  # an irrigation over several days shows no clock times
    tiles.append(("Date", day(r.start_of(op)), times))
    if r.kind == "irrigation":
        per_ha, whole = _water_m3(value, unit, r.area_for(op))
        tiles.append(("Water", f"{number(per_ha / 10)} mm" if per_ha is not None else amount(value, unit),
                      f"{number(per_ha)} m³/ha" if per_ha is not None else ""))
        tiles.append(("Whole field", f"{number(whole)} m³" if whole is not None else DASH,
                      irrigation_system_text(op.usesIrrigationSystem)))
    else:
        product, what = r.product_of(op)
        tiles.append(("Product", product or DASH, what))
        total = field_total(value, unit, r.area_for(op))
        tiles.append(("Rate" if r.kind == "fertilisation" else "Dose", amount(value, unit),
                      (total or "") + (" in all" if total else "")))
    return tiles


def _count_tile(r: _OperationsReport, label: str) -> tuple:
    """How many records were done, and over which days."""
    done = r.done
    return (label, str(len(done)),
            span(r.start_of(done[0]), r.start_of(done[-1])) if len(done) > 1
            else (day(r.start_of(done[0])) if done else ""))


def _water_chart_points(r: _OperationsReport, totals: list) -> list:
    """(day, mm) per irrigation for the chart, on one parcel only."""
    if not r.one_parcel:
        return []
    return [(r.start_of(op), p / 10) for op, (p, _) in zip([o for o in r.done if o.hasAppliedAmount], totals)
            if p is not None and op.hasStartDatetime]


def _irrigation_tiles(r: _OperationsReport) -> tuple[list, list]:
    totals = [_water_m3(op.hasAppliedAmount.numericValue, op.hasAppliedAmount.unit, r.area_for(op))
              for op in r.done if op.hasAppliedAmount]
    whole = [t for _, t in totals if t is not None]
    per_ha = [p for p, _ in totals if p is not None]
    tiles = [_count_tile(r, "Irrigations")]
    if whole:
        tiles.append(("Water applied", f"{number(sum(whole))} m³",
                      f"{number(sum(per_ha) / 10)} mm over the field" if per_ha and r.one_parcel else "all parcels"))
    # The hours irrigated, from the records' start and end; the average per irrigation is in the Totals table.
    durations = [s for s in map(_seconds_irrigated, r.done) if s is not None]
    if durations:
        tiles.append(("Time irrigated", duration_text(sum(durations)),
                      f"average {duration_text(sum(durations) / len(durations))}" if len(durations) == len(r.done)
                      else f"{len(durations)} of {len(r.done)} with an end time"))
    elif per_ha and r.one_parcel:
        tiles.append(("Per irrigation", f"{number(sum(per_ha) / len(per_ha) / 10)} mm",
                      f"average, {number(sum(per_ha) / len(per_ha))} m³/ha"))
    return tiles, _water_chart_points(r, totals)


def _product_tiles(r: _OperationsReport) -> list:
    counted = KINDS[r.kind][3]
    products = {r.product_of(op)[0] for op in r.done}
    products.discard("")
    tiles = [_count_tile(r, counted.capitalize()), ("Products", str(len(products)), ", ".join(sorted(products))[:60])]
    if r.ctx and r.ctx.crops:
        tiles.append(("Crop", r.ctx.crops[0].get("name") or DASH,
                      f"Variety {(r.ctx.crops[0].get('cropSpecies') or {}).get('variety')}"
                      if (r.ctx.crops[0].get("cropSpecies") or {}).get("variety") else ""))
    return tiles


def _key_figures(pdf: ReportPDF, r: _OperationsReport) -> None:
    """The key figures, and for irrigation on one parcel a chart of the water per irrigation."""
    tiles = []
    if r.ctx and r.ctx.area_m2:
        tiles.append(("Field area", hectares_text(r.ctx.area_m2), f"{r.ctx.area_m2:,.0f} m²"))
    chart_points = []
    if r.single_record and r.operations:
        tiles += _single_record_tiles(r)
    elif r.kind == "irrigation":
        more, chart_points = _irrigation_tiles(r)
        tiles += more
    else:
        tiles += _product_tiles(r)
    pdf.key_figures(tiles)

    if len(chart_points) >= 2:
        pdf.heading("Water per irrigation", needs=70)
        image = bar_chart(chart_points, "mm", kind="irrigation")
        y = pdf.get_y()
        pdf.image(image, x=LEFT, y=y, w=CONTENT_WIDTH)
        pdf.set_y(y + 58 + 6)


def _irrigation_cells(op, value, unit, ha: float, notes: str) -> list:
    water = f"**{amount(value, unit)}**"
    per_ha, whole = _water_m3(value, unit, ha)
    if per_ha is not None and unit_text(unit) != "mm":
        water += f"\n{number(per_ha / 10)} mm"
    return [irrigation_system_text(op.usesIrrigationSystem), notes, water,
            f"{number(whole)} m³" if whole is not None and unit_text(unit) != "m³" else DASH,
            plain(op.responsibleAgent) or DASH]


def _product_cells(r: _OperationsReport, op, value, unit, ha: float, notes: str) -> list:
    """Product (with what it is), notes, the method for a fertiliser, the rate or dose, its total and who applied it."""
    if r.kind == "fertilisation":
        product, what = r.names.product("fertilizers", op.usesFertilizer)
        return [(f"**{plain(product)}**" if product else DASH) + (f"\n{plain(what)}" if what else ""), notes,
                plain(op.hasApplicationMethod) or DASH, f"**{amount(value, unit)}**",
                field_total(value, unit, ha) or DASH, plain(op.responsibleAgent) or DASH]
    product, substance = r.names.product("pest", op.usesPesticide)
    return [(f"**{plain(product)}**" if product else DASH) + (f"\n{plain(substance)}" if substance else ""),
            notes, f"**{amount(value, unit)}**", field_total(value, unit, ha) or DASH,
            plain(op.responsibleAgent) or DASH]


def _record_row(r: _OperationsReport, op) -> list:
    value = op.hasAppliedAmount.numericValue if op.hasAppliedAmount else None
    unit = op.hasAppliedAmount.unit if op.hasAppliedAmount else None
    ha = r.area_for(op)
    when = span(r.start_of(op), r.clock_for(op)(op.hasEndDatetime), with_times=True)
    if r.kind == "irrigation" and _seconds_irrigated(op) is not None:
        when += f"\n{duration_text(_seconds_irrigated(op))}"
    if op.hasStartDatetime and op.hasStartDatetime > r.now:
        when += "\nPlanned"
    notes = "\n".join(p for p in (plain(op.title), plain(op.details)) if p) or DASH
    row = [when]
    if not r.one_parcel:
        row.append(plain(r.names.parcel(op.operatedOn)) or DASH)
    if r.kind == "irrigation":
        return row + _irrigation_cells(op, value, unit, ha, notes)
    return row + _product_cells(r, op, value, unit, ha, notes)


def _record_columns(r: _OperationsReport) -> tuple[list, list, list]:
    if r.kind == "irrigation":
        headings = ["Date and time", "System", "Notes", "Water", "Total", "Applied by"]
        widths, aligns = [24, 22, 48, 24, 24, 36], ["LEFT", "LEFT", "LEFT", "RIGHT", "RIGHT", "LEFT"]
    elif r.kind == "fertilisation":
        headings = ["Date and time", "Fertiliser", "Purpose", "Method", "Rate", "Total", "Applied by"]
        widths, aligns = [24, 34, 30, 24, 19, 17, 30], ["LEFT", "LEFT", "LEFT", "LEFT", "RIGHT", "RIGHT", "LEFT"]
    else:
        headings = ["Date and time", "Product and active substance", "Reason", "Dose", "Total", "Applied by"]
        widths, aligns = [24, 38, 46, 19, 19, 32], ["LEFT", "LEFT", "LEFT", "RIGHT", "RIGHT", "LEFT"]
    if not r.one_parcel:
        headings.insert(1, "Parcel")
        widths.insert(1, 26)
        aligns.insert(1, "LEFT")
        widths[3] -= 14  # notes, purpose or reason
        widths[2] -= 4 if r.kind == "irrigation" else 6
        widths[-1] -= 2
        widths[-2] -= 2 if r.kind == "irrigation" else 0
    return headings, widths, aligns


def _records(pdf: ReportPDF, r: _OperationsReport) -> None:
    """The table of records, with a note on how its totals are worked out."""
    _, _, section_title, counted = KINDS[r.kind]
    rows = [_record_row(r, op) for op in r.operations]
    headings, widths, aligns = _record_columns(r)
    pdf.section("Record" if r.single_record else section_title, r.kind,
                "" if r.single_record or not rows else f"{len(rows)} {counted}", needs=pdf.needs_for(rows, widths))
    if rows:
        pdf.data_table(headings, rows, widths, aligns)
        per_ha = any(per_hectare(op.hasAppliedAmount.unit) for op in r.operations if op.hasAppliedAmount)
        if r.kind != "irrigation" and per_ha:
            pdf.note("Totals are the rate times the parcel area, assuming the whole parcel was treated."
                     if r.kind == "protection" else "Totals are the rate times the parcel area.")
        if r.kind == "irrigation":
            pdf.note("1 mm of water is 10 m³ per hectare.")
    else:
        pdf.nothing(f"No {section_title.lower()} were recorded in this period.")


def _water_totals(pdf: ReportPDF, r: _OperationsReport) -> None:
    figures = [_water_m3(op.hasAppliedAmount.numericValue, op.hasAppliedAmount.unit, r.area_for(op))
               for op in r.done if op.hasAppliedAmount]
    per_ha = [p for p, _ in figures if p is not None]
    whole = [w for _, w in figures if w is not None]
    if per_ha and r.one_parcel:
        summary = [
            ["**Water applied**", f"{number(sum(per_ha) / 10)} mm", f"{number(sum(per_ha))} m³/ha",
             f"{number(sum(whole))} m³" if whole else DASH],
            ["Average irrigation", f"{number(sum(per_ha) / len(per_ha) / 10)} mm",
             f"{number(sum(per_ha) / len(per_ha))} m³/ha",
             f"{number(sum(whole) / len(whole))} m³" if whole else DASH],
            ["Largest irrigation", f"{number(max(per_ha) / 10)} mm", f"{number(max(per_ha))} m³/ha",
             f"{number(max(whole))} m³" if whole else DASH],
            ["Smallest irrigation", f"{number(min(per_ha) / 10)} mm", f"{number(min(per_ha))} m³/ha",
             f"{number(min(whole))} m³" if whole else DASH],
        ]
        pdf.section("Totals", r.kind, needs=50)
        pdf.data_table(["", "Depth", "Per hectare", "Whole field"], summary, (70, 36, 36, 36),
                       ("LEFT", "RIGHT", "RIGHT", "RIGHT"))


def _product_totals(pdf: ReportPDF, r: _OperationsReport) -> None:
    counted = KINDS[r.kind][3]
    per_product: dict = {}
    for op in r.done:
        if not op.hasAppliedAmount:
            continue
        product = r.product_of(op)[0] or "No product named"
        value, unit, ha = op.hasAppliedAmount.numericValue, op.hasAppliedAmount.unit, r.area_for(op)
        total_text = field_total(value, unit, ha)
        base = unit_text(unit).replace("/ha", "") if per_hectare(unit) else unit_text(unit)
        entry = per_product.setdefault((product, base), {"count": 0, "total": 0.0, "known": True})
        entry["count"] += 1
        if total_text and ha:
            entry["total"] += value * ha
        elif not per_hectare(unit):
            entry["total"] += value
        else:
            entry["known"] = False
    if per_product:
        summary = [[f"**{plain(product)}**", str(e["count"]),
                    f"{number(e['total'])} {base}" if e["known"] else DASH]
                   for (product, base), e in sorted(per_product.items())]
        pdf.section("Totals by product", r.kind, needs=pdf.table_height(summary, (90, 40, 48)) + 12)
        pdf.data_table(["Product", counted.capitalize(), "Total used"], summary, (90, 40, 48),
                       ("LEFT", "RIGHT", "RIGHT"))


def create_pdf_from_operations(
    operations: List[IrrigationOperation] | List[FertilizationOperation | CropProtectionOperation],
    token: dict[str, str] = None,
    data_used: bool = False,
    parcel_id: str = None,
    from_date: datetime.date = None,
    to_date: datetime.date = None,
    kind: str = "irrigation",
    report_id: str = None,
    single_record: bool = False,
):
    """Create the PDF for irrigation, fertilisation or crop protection operations.

    One parcel's (with its details and map), all parcels' (with a Parcel column), or a single record.
    """
    report_title, record_title, _, _ = KINDS[kind]
    r = _operations_report(operations, kind, token, data_used, parcel_id, single_record)

    pdf = ReportPDF(record_title if single_record else report_title, report_id=report_id, created=r.clock.today())
    pdf.add_page()
    _title(pdf, r, from_date, to_date)
    _key_figures(pdf, r)
    if r.ctx:
        farm_and_parcel(pdf, r.ctx)
    _records(pdf, r)
    if not single_record and len(r.done) > 1:
        if kind == "irrigation":
            _water_totals(pdf, r)
        else:
            _product_totals(pdf, r)

    pdf.ln(3)
    pdf.paragraph("About this report: it lists what was recorded in OpenAgri's farm calendar. Check the records "
                  "with the people who did the work before relying on them.", size=7.6, color=(80, 91, 102))
    return pdf


def process_irrigation_fertilization_data(
    data,
    token: dict[str, str],
    pdf_file_name: str,
    from_date: datetime.date = None,
    to_date: datetime.date = None,
    operation_id: str = None,
    parcel_id: str = None,
    kind: str = "irrigation",
) -> None:
    """Process irrigation data and generate PDF report."""
    data_used = False
    url_use, _, kind_name = SOURCES[kind]

    if operation_id:
        json_data = make_get_request(
            url=f"{settings.REPORTING_FARMCALENDAR_BASE_URL}{settings.REPORTING_FARMCALENDAR_URLS[url_use]}{operation_id}/",
            token=token,
            params={"format": "json"},
        )
        if not json_data:
            raise HTTPException(
                status_code=422,
                detail=f"Couldn't read {kind_name} operation {operation_id} from Farm Calendar; "
                       "it may have been deleted.",
            )

        json_data = [json_data]

    else:
        if not data:
            params = {"format": "json"}
            if parcel_id:
                params["parcel"] = parcel_id

            decode_dates_filters(params, from_date, to_date)
            json_data = make_get_request(
                url=f"{settings.REPORTING_FARMCALENDAR_BASE_URL}{settings.REPORTING_FARMCALENDAR_URLS[url_use]}",
                token=token,
                params=params,
            )
            if json_data is None:
                raise HTTPException(
                    status_code=500,
                    detail=f"Couldn't read the {kind_name} operations from Farm Calendar. Please try again later.",
                )

        else:
            data_used = True
            json_data = json.loads(data)
            if json_data:
                json_data = json_data["@graph"]

    if json_data:
        operations = parse_operations(json_data, kind)
    else:
        operations = []

    try:
        pdf = create_pdf_from_operations(
            operations,
            token,
            data_used,
            parcel_id=parcel_id,
            from_date=from_date,
            to_date=to_date,
            kind=kind,
            report_id=pdf_file_name.split("/")[-1],
            single_record=bool(operation_id),
        )
    except Exception as e:
        logger.exception(f"PDF generation of the {kind_name} report failed")
        raise HTTPException(
            status_code=500, detail=f"PDF generation of the {kind_name} report failed."
        ) from e
    pdf_dir = f"{settings.PDF_DIRECTORY}{pdf_file_name}"
    os.makedirs(os.path.dirname(f"{pdf_dir}.pdf"), exist_ok=True)
    pdf.output(f"{pdf_dir}.pdf")
    notify_stress_test_callback(pdf_file_name)
