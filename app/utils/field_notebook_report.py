"""The field notebook: everything recorded for a parcel in one document, for a farm's records and audits."""

import datetime
import logging
import os
from dataclasses import dataclass, field
from typing import Optional

from fastapi import HTTPException

from core import settings
from schemas import IrrigationOperation, FertilizationOperation, CropProtectionOperation, QualityCertification
from schemas.compost import CropObservation
from utils import decode_dates_filters, notify_stress_test_callback
from utils.json_handler import make_get_request
from utils.report_context import (
    Names, ParcelContext, farm_and_parcel, fc_list, geolocator, irrigation_system_text, load_parcel,
)
from utils.report_style import (
    DASH, MONTHS, LocalTime, ReportPDF, count, day, amount, as_datetime, day_long, field_total, hectares_text, number,
    period_text, plain, span, unit_text, water_m3,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# Farm Calendar's crop season records (activity types 15-18). An older Farm Calendar without them gives
# empty lists, and the notebook simply has no crop season section then.
SEASON_LISTS = (
    ("start_cultivation", "start"),
    ("crop_planting", "planting"),
    ("crop_harvest", "harvest"),
    ("end_cultivation", "end"),
)


def _fetch_list(url_key: str, token: str, params: dict) -> list:
    """Generic list fetch from farmcalendar. Returns [] on any failure."""
    result = make_get_request(
        url=f"{settings.REPORTING_FARMCALENDAR_BASE_URL}{settings.REPORTING_FARMCALENDAR_URLS[url_key]}",
        token=token,
        params=params,
    )
    return result if isinstance(result, list) else []


def _base_params(parcel_id: str, from_date, to_date) -> dict:
    params = {"format": "json"}
    if parcel_id:
        params["parcel"] = parcel_id
    decode_dates_filters(params, from_date, to_date)
    return params


def _number(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _season_entries(season_records: dict | None, clock: LocalTime) -> list[dict]:
    entries = []
    for kind, records in (season_records or {}).items():
        for r in records or []:
            if not isinstance(r, dict):
                continue
            entries.append({
                "kind": kind,
                "start": clock(as_datetime(r.get("hasStartDatetime"))),
                "end": clock(as_datetime(r.get("hasEndDatetime"))),
                "title": r.get("title") or "",
                "details": r.get("details") or "",
                "by": r.get("responsibleAgent") or "",
                "crop": r.get("hasAgriCrop"),
                "area_m2": _number(r.get("hasArea")),
                "applied": r.get("hasAppliedAmount") or None,
                "produced": r.get("productionAmount") or None,
                "planting_from": r.get("plantingFrom") or "",
                "season": r.get("cultivationSeason") or "",
            })
    entries.sort(key=lambda e: e["start"] or datetime.datetime.min.replace(tzinfo=datetime.timezone.utc))
    return entries


def _date_or_text(value):
    """A date typed as 2026-03-01 is shown as 1 Mar 2026; anything else as typed."""
    if not value:
        return value
    try:
        return day(datetime.date.fromisoformat(str(value).strip()[:10]))
    except ValueError:
        return plain(value)


def _from_seed(entry: dict) -> bool:
    return (entry.get("planting_from") or "seed").strip().lower() in ("seed", "seeds", "sowing")


def _when_cell(start, end, now, with_times=True) -> str:
    text = span(start, end, with_times=with_times)
    if start and start > now:
        text += "\nPlanned"
    return text


def _table_section(pdf: ReportPDF, title: str, kind: str, count_text: str, headings: list, rows: list,
                   widths, aligns, empty_text: str, note: str | None = None) -> None:
    """A section title, then its table (kept with the title when short) or a box saying there is nothing."""
    pdf.section(title, kind, count_text if rows else "", needs=pdf.needs_for(rows, widths))
    if not rows:
        pdf.nothing(empty_text)
        return
    pdf.data_table(headings, rows, widths, aligns)
    if note:
        pdf.note(note)


def _season_amount(e: dict, area_ha: float) -> str:
    """What a season record says was applied (with the field's total) or produced (with the yield per hectare)."""
    quantity = DASH
    if e["applied"]:
        value, unit = e["applied"].get("numericValue"), e["applied"].get("unit")
        quantity = f"**{amount(value, unit)}**"
        total = field_total(value, unit, area_ha)
        if total:
            quantity += f"\n{total} in all"
    elif e["produced"]:
        value, unit = e["produced"].get("hasValue", e["produced"].get("numericValue")), e["produced"].get("unit")
        quantity = f"**{amount(value, unit)}**"
        if area_ha and _number(value) is not None and unit and "/" not in unit:
            quantity += f"\n{number(_number(value) / area_ha)} {unit_text(unit)}/ha"
    return quantity


def _season_row(e: dict, ha: float, names: Names, several_crops: bool, now) -> list[str]:
    what = {"start": "Start of cultivation", "end": "End of cultivation", "harvest": "Harvest"}.get(e["kind"])
    if e["kind"] == "planting":
        source = f" ({e['planting_from'].lower()})" if e["planting_from"] else ""
        what = "Sowing" if _from_seed(e) else "Planting" + source
    lines = [f"**{what}**"]
    title = plain(e["title"])
    if title and not title.lower().startswith(what.lower().split(" (")[0]):
        lines.append(title)
    if e["season"]:
        lines.append(f"Season {e['season'].replace('-', chr(0x2013))}")
    if several_crops and e["crop"]:
        crop = names.crop(e["crop"])
        if crop:
            lines.append(crop)
    if e["details"]:
        lines.append(plain(e["details"]))
    area_ha = (e["area_m2"] or 0) / 10000 or ha
    return [_when_cell(e["start"], e["end"], now, with_times=False), "\n".join(lines), _season_amount(e, area_ha),
            plain(e["by"]) or DASH]


# The kinds of record a notebook can list, as the field-notebook endpoint names them.
SECTIONS = frozenset({"irrigation", "fertilization", "pesticides", "observations"})


@dataclass
class FieldNotebook:
    """Everything a field notebook lists, gathered from Farm Calendar before it is drawn."""

    parcel_id: Optional[str] = None
    from_date: Optional[datetime.date] = None
    to_date: Optional[datetime.date] = None
    irrigation_ops: list = field(default_factory=list)
    fertilization_ops: list = field(default_factory=list)
    pesticide_ops: list = field(default_factory=list)
    observations: list = field(default_factory=list)
    season_records: Optional[dict] = None
    crops: Optional[list] = None
    certification: Optional[QualityCertification] = None
    sections: frozenset = SECTIONS


@dataclass
class _NotebookContext:
    """What every part of the notebook needs: the parcel, its clock and area, and the records in time order."""

    ctx: Optional[ParcelContext]
    clock: LocalTime
    ha: float
    names: Names
    now: datetime.datetime
    season: list
    pesticide_ops: list
    fertilization_ops: list
    irrigation_ops: list
    observations: list
    sections: frozenset

    def start_of(self, op):
        """When an operation started, in local time; None when it has no start."""
        return self.clock(op.hasStartDatetime) if op.hasStartDatetime else None

    def obs_time(self, o):
        """When an observation was made, in local time."""
        return self.clock(o.hasStartDatetime or o.phenomenonTime)


def _in_time_order(book: FieldNotebook, clock: LocalTime) -> tuple:
    """The crop protection, fertilisation, irrigation and observation records, each in time order.

    A section left out of the notebook gives none.
    """

    def start_of(op):
        return clock(op.hasStartDatetime) if op.hasStartDatetime else None

    def obs_time(o):
        return clock(o.hasStartDatetime or o.phenomenonTime)

    def wanted(section, items, key):
        if section not in book.sections:
            return []
        return sorted(items or [], key=lambda x: key(x) or datetime.datetime.min.replace(tzinfo=datetime.timezone.utc))

    return (wanted("pesticides", book.pesticide_ops, start_of),
            wanted("fertilization", book.fertilization_ops, start_of),
            wanted("irrigation", book.irrigation_ops, start_of),
            wanted("observations", book.observations, obs_time))


def _notebook_context(book: FieldNotebook, token: str, parcel: Optional[ParcelContext]) -> _NotebookContext:
    ctx = parcel or (load_parcel(book.parcel_id, token, geolocator) if book.parcel_id else None)
    if ctx and not ctx.crops and book.crops:
        ctx.crops = book.crops
    clock = ctx.clock if ctx else LocalTime()
    pesticide_ops, fertilization_ops, irrigation_ops, observations = _in_time_order(book, clock)
    return _NotebookContext(
        ctx=ctx, clock=clock, ha=ctx.hectares if ctx else 0.0, names=Names(token),
        now=datetime.datetime.now(datetime.timezone.utc), season=_season_entries(book.season_records, clock),
        pesticide_ops=pesticide_ops, fertilization_ops=fertilization_ops, irrigation_ops=irrigation_ops,
        observations=observations, sections=book.sections,
    )


def _title(pdf: ReportPDF, n: _NotebookContext, book: FieldNotebook) -> None:
    starts = [e["start"] for e in n.season if e["start"]]
    starts += [n.start_of(o) for o in n.pesticide_ops + n.fertilization_ops + n.irrigation_ops if o.hasStartDatetime]
    starts += [n.obs_time(o) for o in n.observations if n.obs_time(o)]
    period = period_text(book.from_date, book.to_date, today=n.clock.today())
    if starts and not book.from_date:
        period += f" (the first is from {day_long(min(starts))})"
    pdf.title_block(n.ctx.title if n.ctx else "All parcels", n.ctx.subtitle if n.ctx else "",
                    [f"{period}. Times are {n.clock.label}."])


def _crop_tile(ctx: ParcelContext) -> tuple:
    first = ctx.crops[0]
    species = first.get("cropSpecies") or {}
    variety = species.get("variety")
    sub = f"Variety {variety}" if variety else ""
    if len(ctx.crops) > 1:
        sub = f"and {len(ctx.crops) - 1} more"
    return ("Crop", first.get("name") or species.get("name") or DASH, sub)


def _sowing_tile(done_plantings: list) -> tuple:
    if not done_plantings:
        return ("Sown", "Not recorded", "")
    p = done_plantings[-1]
    rate = amount(p["applied"].get("numericValue"), p["applied"].get("unit")) if p["applied"] else ""
    label = "Sown" if _from_seed(p) else "Planted"
    return (label, span(p["start"], p["end"]), rate)


def _harvest_tile(done_harvests: list, ha: float, pesticide_ops: list) -> tuple:
    """What was harvested; without a harvest, how many crop protection treatments there were."""
    if not done_harvests:
        return ("Treatments", str(len(pesticide_ops)), "crop protection records")
    units = {e["produced"].get("unit") for e in done_harvests}
    if len(units) != 1:
        return ("Harvests", str(len(done_harvests)), "see Crop season")
    unit = units.pop()
    total = sum(_number(e["produced"].get("hasValue")) or 0 for e in done_harvests)
    sub = f"{number(total / ha)} {unit_text(unit)}/ha" if ha and "/" not in (unit or "") else ""
    sub += ("  ·  " if sub else "") + (span(done_harvests[0]["start"], done_harvests[-1]["end"])
                                       if len(done_harvests) == 1 else f"{len(done_harvests)} harvests")
    return ("Harvested", amount(total, unit), sub)


def _key_figures(pdf: ReportPDF, n: _NotebookContext) -> None:
    ctx = n.ctx
    done_plantings = [e for e in n.season if e["kind"] == "planting" and e["start"] and e["start"] <= n.now]
    done_harvests = [e for e in n.season
                     if e["kind"] == "harvest" and e["start"] and e["start"] <= n.now and e["produced"]]
    tiles = []
    if ctx and ctx.area_m2:
        tiles.append(("Field area", hectares_text(ctx.area_m2), f"{ctx.area_m2:,.0f} m²"))
    if ctx and ctx.crops:
        tiles.append(_crop_tile(ctx))
    tiles.append(_sowing_tile(done_plantings))
    tiles.append(_harvest_tile(done_harvests, n.ha, n.pesticide_ops))
    pdf.key_figures(tiles)


def _season_band(season: list):
    """From the first start of cultivation to the last end of cultivation; None without both."""
    starts_c = [e for e in season if e["kind"] == "start" and e["start"]]
    ends_c = [e for e in season if e["kind"] == "end" and e["start"]]
    return (min(e["start"] for e in starts_c), max(e["start"] for e in ends_c)) if starts_c and ends_c else None


def _season_markers(season: list) -> list:
    """Sowing and harvest marks; a single sowing or harvest also gets its date written next to it."""
    season_events = []
    plantings = [e for e in season if e["kind"] == "planting" and e["start"]]
    harvests = [e for e in season if e["kind"] == "harvest" and e["start"]]
    for i, e in enumerate(plantings):
        label = (f"{'Sown' if _from_seed(e) else 'Planted'} {e['start'].day} {MONTHS[e['start'].month - 1]}"
                 if i == 0 and len(plantings) == 1 else None)
        season_events.append({"when": e["start"], "marker": "diamond", "kind": "sowing", "label": label})
    for e in harvests:
        label = f"Harvested {e['start'].day} {MONTHS[e['start'].month - 1]}" if len(harvests) == 1 else None
        season_events.append({"when": e["start"], "marker": "diamond", "kind": "harvest", "label": label})
    return season_events


def _season_at_a_glance(pdf: ReportPDF, n: _NotebookContext) -> None:
    lanes = [{"label": "Crop season", "kind": "season", "band": _season_band(n.season),
              "events": _season_markers(n.season)}]
    for section, label, kind, ops in (("pesticides", "Crop protection", "protection", n.pesticide_ops),
                                      ("fertilization", "Fertilisation", "fertilisation", n.fertilization_ops),
                                      ("irrigation", "Irrigation", "irrigation", n.irrigation_ops)):
        if section in n.sections:
            lanes.append({"label": label, "kind": kind,
                          "events": [{"when": n.start_of(o)} for o in ops if o.hasStartDatetime]})
    if "observations" in n.sections:
        lanes.append({"label": "Observations", "kind": "observation",
                      "events": [{"when": n.obs_time(o)} for o in n.observations if n.obs_time(o)]})
    pdf.timeline(lanes)


def _crop_season(pdf: ReportPDF, n: _NotebookContext) -> None:
    several = bool(n.ctx and len(n.ctx.crops) > 1)
    season_rows = [_season_row(e, n.ha, n.names, several, n.now) for e in n.season]
    widths = (24, 80, 34, 40)
    # Without records this section keeps 30 free, where the others keep 26; the notebook has always done so.
    pdf.section("Crop season", "season", f"{len(n.season)} records" if n.season else "",
                needs=pdf.needs_for(season_rows, widths) if season_rows else 30)
    if n.season:
        pdf.data_table(["Date", "What happened", "Amount", "Done by"], season_rows, widths,
                       ("LEFT", "LEFT", "RIGHT", "LEFT"))
    else:
        pdf.nothing("No start of cultivation, sowing, harvest or end of cultivation was recorded in this period.")


def _crop_protection(pdf: ReportPDF, n: _NotebookContext) -> None:
    ha, clock = n.ha, n.clock
    rows = []
    for op in n.pesticide_ops:
        product, substance = n.names.product("pest", op.usesPesticide)
        value = op.hasAppliedAmount.numericValue if op.hasAppliedAmount else None
        unit = op.hasAppliedAmount.unit if op.hasAppliedAmount else None
        reason = "\n".join(p for p in (plain(op.title), plain(op.details)) if p)
        rows.append([_when_cell(n.start_of(op), clock(op.hasEndDatetime), n.now),
                     (f"**{plain(product)}**" if product else DASH) + (f"\n{plain(substance)}" if substance else ""),
                     reason or DASH, f"**{amount(value, unit)}**", field_total(value, unit, ha) or DASH,
                     plain(op.responsibleAgent) or DASH])
    _table_section(
        pdf, "Crop protection", "protection", count(len(rows), "treatment"),
        ["Date and time", "Product and active substance", "Reason", "Dose", "Total", "Applied by"], rows,
        (24, 38, 46, 19, 19, 32), ("LEFT", "LEFT", "LEFT", "RIGHT", "RIGHT", "LEFT"),
        "No crop protection treatment was recorded in this period.",
        f"Totals are the dose times the parcel area ({ha:.2f} ha), assuming the whole parcel was treated."
        if ha else None)


def _fertilisation(pdf: ReportPDF, n: _NotebookContext) -> None:
    ha, clock = n.ha, n.clock
    rows = []
    for op in n.fertilization_ops:
        product, kind = n.names.product("fertilizers", op.usesFertilizer)
        value = op.hasAppliedAmount.numericValue if op.hasAppliedAmount else None
        unit = op.hasAppliedAmount.unit if op.hasAppliedAmount else None
        purpose = "\n".join(p for p in (plain(op.title), plain(op.details)) if p)
        rows.append([_when_cell(n.start_of(op), clock(op.hasEndDatetime), n.now),
                     (f"**{plain(product)}**" if product else DASH) + (f"\n{plain(kind)}" if kind else ""),
                     purpose or DASH, plain(op.hasApplicationMethod) or DASH, f"**{amount(value, unit)}**",
                     field_total(value, unit, ha) or DASH, plain(op.responsibleAgent) or DASH])
    _table_section(
        pdf, "Fertilisation", "fertilisation", count(len(rows), "application"),
        ["Date and time", "Fertiliser", "Purpose", "Method", "Rate", "Total", "Applied by"], rows,
        (24, 34, 30, 24, 19, 17, 30), ("LEFT", "LEFT", "LEFT", "LEFT", "RIGHT", "RIGHT", "LEFT"),
        "No fertiliser application was recorded in this period.",
        f"Totals are the rate times the parcel area ({ha:.2f} ha)." if ha else None)


def _irrigation(pdf: ReportPDF, n: _NotebookContext) -> None:
    ha, clock = n.ha, n.clock
    rows = []
    total_m3 = 0.0
    for op in n.irrigation_ops:
        value = op.hasAppliedAmount.numericValue if op.hasAppliedAmount else None
        unit = op.hasAppliedAmount.unit if op.hasAppliedAmount else None
        dose = f"**{amount(value, unit)}**"
        # The same conversions as the irrigation report (water_m3): mm and m³/ha are two ways of writing one
        # depth, and the whole-field total is counted in m³ whichever unit was recorded.
        per_ha, whole = water_m3(value, unit, ha)
        if per_ha is not None and unit_text(unit) == "m³/ha":
            dose += f"\n{number(per_ha / 10)} mm"
        elif per_ha is not None and unit_text(unit) == "mm":
            dose += f"\n{number(per_ha)} m³/ha"
        total = f"{number(whole)} m³" if whole is not None and unit_text(unit) != "m³" else None
        if whole is not None:
            total_m3 += whole
        rows.append([_when_cell(n.start_of(op), clock(op.hasEndDatetime), n.now),
                     irrigation_system_text(op.usesIrrigationSystem),
                     "\n".join(p for p in (plain(op.title), plain(op.details)) if p) or DASH,
                     dose, total or DASH, plain(op.responsibleAgent) or DASH])
    note = None
    if total_m3:
        note = (f"In all {number(total_m3)} m³ of water" + (f" on {ha:.2f} ha" if ha else "")
                + ". 1 mm of water is 10 m³ per hectare.")
    _table_section(
        pdf, "Irrigation", "irrigation", count(len(rows), "irrigation"),
        ["Date and time", "System", "Notes", "Water", "Total", "Applied by"], rows,
        (24, 22, 48, 24, 24, 36), ("LEFT", "LEFT", "LEFT", "RIGHT", "RIGHT", "LEFT"),
        "No irrigation was recorded for this parcel in this period.", note)


def _observation_row(n: _NotebookContext, o) -> list:
    prop = plain(o.observedProperty) or plain(o.title) or DASH
    result = DASH
    if o.hasResult and o.hasResult.hasValue not in (None, ""):
        unit = unit_text(o.hasResult.unit)
        result = f"**{plain(o.hasResult.hasValue)}**" + (
            ("\n" if len(unit) > 6 else " ") + unit if unit else "")
    notes = [plain(o.details)] if o.details else []
    title = plain(o.title)
    if title and o.observedProperty and title.lower() != prop.lower() and not (
            o.hasResult and o.hasResult.hasValue and str(o.hasResult.hasValue) in title):
        notes.insert(0, title)
    return [_when_cell(n.obs_time(o), None, n.now, with_times=False), prop, result, "\n".join(notes) or DASH]


def _observations(pdf: ReportPDF, n: _NotebookContext) -> None:
    rows = [_observation_row(n, o) for o in n.observations]
    _table_section(
        pdf, "Observations", "observation", count(len(rows), "observation"),
        ["Date", "Observed", "Result", "Notes"], rows, (24, 52, 32, 70), ("LEFT", "LEFT", "LEFT", "LEFT"),
        "No observation was recorded in this period.")


def _certification(pdf: ReportPDF, cert: Optional[QualityCertification]) -> None:
    """The quality certification, when one was given, in two columns."""
    cert = cert or QualityCertification()
    certification = [
        ("Certification", cert.cert_type), ("Number or reference", cert.cert_number),
        ("Issued by", cert.cert_issuing_body), ("Issued on", cert.cert_issue_date),
        ("Valid until", cert.cert_expiry_date), ("Notes", cert.cert_notes),
    ]
    if any(value for _, value in certification):
        certification = [(label, _date_or_text(value)) for label, value in certification]
        filled = [item for item in certification if item[1]]
        half = (len(filled) + 1) // 2
        pdf.section("Quality certification", "season", needs=40)
        top = pdf.get_y()
        left = pdf.facts(filled[:half], x=16, y=top, w=86)
        right = pdf.facts(filled[half:], x=110, y=top, w=84)
        pdf.set_y(max(left, right) + 2)


def create_field_notebook_pdf(
    notebook: FieldNotebook,
    token: str,
    report_id: str = None,
    parcel: ParcelContext = None,
) -> ReportPDF:
    """The field notebook of a parcel, from records already read from Farm Calendar."""
    n = _notebook_context(notebook, token, parcel)
    pdf = ReportPDF("Field notebook", report_id=report_id, created=n.clock.today())
    pdf.add_page()
    _title(pdf, n, notebook)
    _key_figures(pdf, n)
    _season_at_a_glance(pdf, n)
    if n.ctx:
        farm_and_parcel(pdf, n.ctx)
    else:
        pdf.nothing("The parcel couldn't be read, so its details and map are left out.")

    pdf.add_page()
    _crop_season(pdf, n)
    if "pesticides" in notebook.sections:
        _crop_protection(pdf, n)
    if "fertilization" in notebook.sections:
        _fertilisation(pdf, n)
    if "irrigation" in notebook.sections:
        _irrigation(pdf, n)
    if "observations" in notebook.sections:
        _observations(pdf, n)
    _certification(pdf, notebook.certification)

    pdf.ln(3)
    pdf.paragraph("About this notebook: it lists what was recorded for this parcel in OpenAgri's farm calendar. "
                  "Product names come from the registers loaded into OpenAgri. Check the records with the people "
                  "who did the work before handing the notebook on.", size=7.6, color=(80, 91, 102))
    return pdf


def process_field_notebook_data(
    token: str,
    pdf_file_name: str,
    parcel_id: str = None,
    from_date: datetime.date = None,
    to_date: datetime.date = None,
    certification: Optional[QualityCertification] = None,
    include_irrigation: bool = True,
    include_fertilization: bool = True,
    include_pesticides: bool = True,
    include_observations: bool = True,
) -> None:
    """Fetch all field activity data for a parcel and generate a unified Field Notebook PDF."""
    if not settings.REPORTING_USING_GATEKEEPER:
        raise HTTPException(
            status_code=400,
            detail="Field Notebook report requires Gatekeeper mode (data is fetched from Farm Calendar service).",
        )

    params = _base_params(parcel_id, from_date, to_date)

    raw_irrigations = _fetch_list("irrigations", token, params) if include_irrigation else []
    raw_fertilizations = _fetch_list("fertilization", token, params) if include_fertilization else []
    raw_pesticides = _fetch_list("pesticides", token, params) if include_pesticides else []
    raw_observations = _fetch_list("observations", token, params) if include_observations else []
    season_records = {kind: fc_list(key, token, {k: v for k, v in params.items() if k != "format"})
                      for key, kind in SEASON_LISTS}

    try:
        irrigation_ops = [IrrigationOperation.model_validate(item) for item in raw_irrigations]
    except Exception:
        logger.exception("Error parsing irrigation operations")
        irrigation_ops = []

    try:
        fertilization_ops = [FertilizationOperation.model_validate(item) for item in raw_fertilizations]
    except Exception:
        logger.exception("Error parsing fertilization operations")
        fertilization_ops = []

    try:
        pesticide_ops = [CropProtectionOperation.model_validate(item) for item in raw_pesticides]
    except Exception:
        logger.exception("Error parsing pesticide operations")
        pesticide_ops = []

    try:
        observations = [CropObservation.model_validate(item) for item in raw_observations]
    except Exception:
        logger.exception("Error parsing observations")
        observations = []

    try:
        sections = {name for name, wanted in (
            ("irrigation", include_irrigation), ("fertilization", include_fertilization),
            ("pesticides", include_pesticides), ("observations", include_observations)) if wanted}
        notebook = FieldNotebook(
            parcel_id=parcel_id, from_date=from_date, to_date=to_date, irrigation_ops=irrigation_ops,
            fertilization_ops=fertilization_ops, pesticide_ops=pesticide_ops, observations=observations,
            season_records=season_records, certification=certification, sections=frozenset(sections),
        )
        pdf = create_field_notebook_pdf(notebook, token=token, report_id=pdf_file_name.split("/")[-1])
    except Exception as e:
        logger.exception("Field Notebook PDF generation failed")
        raise HTTPException(
            status_code=400,
            detail=f"Field Notebook PDF generation failed: {e}",
        ) from e

    pdf_dir = f"{settings.PDF_DIRECTORY}{pdf_file_name}"
    os.makedirs(os.path.dirname(f"{pdf_dir}.pdf"), exist_ok=True)
    pdf.output(f"{pdf_dir}.pdf")

    notify_stress_test_callback(pdf_file_name)
