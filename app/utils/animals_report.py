"""The animal report: a herd on a parcel, or one animal, with activities and milk recordings."""

import json
import logging
import os
from dataclasses import dataclass
from typing import List, Union

from fastapi import HTTPException

from core import settings
from utils import decode_dates_filters, notify_stress_test_callback
from schemas.animals import *
import datetime as dt
from utils.generate_aggregation_data import line_chart
from utils.json_handler import make_get_request
from utils.report_context import farm_and_parcel, geolocator, load_parcel
from utils.report_style import (
    CONTENT_WIDTH, DASH, LEFT, LocalTime, ReportPDF, count, day, day_long, number, period_text, plain, span, unit_text,
)


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def parse_animal_data(data: Union[List[dict], str]) -> Optional[List[Animal]]:
    """Parse list of animal records from JSON data."""
    try:
        res = [Animal.model_validate(item) for item in data]
        return res
    except Exception:
        logger.exception("Error parsing animal data")
        return None


def _animal_parcel_id(animal: Animal) -> Optional[str]:
    """Raw id of the parcel an animal is on ("urn:farmcalendar:FarmParcel:<uuid>" -> "<uuid>")."""
    if not animal.hasAgriParcel or not animal.hasAgriParcel.id:
        return None
    return animal.hasAgriParcel.id.split(":")[-1]


def _fetch_animal_activities(animal_id: str, token: dict[str, str], params: dict) -> list:
    """Fetch AnimalActivity and AnimalLactatingActivity records for a FarmAnimal.

    Each raw record is tagged with which endpoint it came from (is_lactating). Returns [] on any failure.

    AnimalLactatingActivity is a subclass of AnimalActivity (Django multi-table
    inheritance, sharing the same primary key as its parent row), so every
    lactating record also comes back from the plain /AnimalActivities/
    endpoint (without its milk fields). Its "@id" there is built from the
    instance's class name at serialization time though, so the two
    representations of the same row get DIFFERENT "@id" strings
    ("...:AnimalActivity:<uuid>" vs "...:AnimalLactatingActivity:<uuid>") even
    though the trailing <uuid> (the actual pk) is identical - dedupe on that
    raw id, not the full "@id" string. Fetch lactating second and let it
    overwrite, so the richer version wins instead of the same activity
    appearing twice.
    """
    if not animal_id:
        return []
    activity_params = {**params, "animal": animal_id}
    by_id: dict = {}
    for url_key, is_lactating in (
        ("animal_activities", False),
        ("animal_lactating_activities", True),
    ):
        url = f'{settings.REPORTING_FARMCALENDAR_BASE_URL}{settings.REPORTING_FARMCALENDAR_URLS[url_key]}'
        result = make_get_request(url=url, token=token, params=activity_params)
        if not isinstance(result, list):
            continue
        for item in result:
            if not isinstance(item, dict):
                continue
            item["is_lactating"] = is_lactating
            item_id = (item.get("@id") or "").split(":")[-1]
            if item_id:
                by_id[item_id] = item
            else:
                by_id[id(item)] = item
    return list(by_id.values())


def _fetch_machine_name(machine_id: str, token: dict[str, str]) -> Optional[str]:
    """Look up an AgriculturalMachine's display name. Returns None on any failure."""
    if not machine_id:
        return None
    result = make_get_request(
        url=f'{settings.REPORTING_FARMCALENDAR_BASE_URL}{settings.REPORTING_FARMCALENDAR_URLS["machines"]}{machine_id}/',
        token=token,
        params={"format": "json"},
    )
    return result.get("name") if isinstance(result, dict) else None


def _collect_machine_names(animal_activities_by_animal: dict, token: dict[str, str]) -> dict[str, str]:
    """Resolve every distinct machine id referenced across all fetched activities, once each."""
    machine_names: dict[str, str] = {}
    if not settings.REPORTING_USING_GATEKEEPER:
        return machine_names
    machine_ids = set()
    for acts in animal_activities_by_animal.values():
        for act in acts:
            for m in act.usesAgriculturalMachinery:
                m_id = (m.get("@id") or "").split(":")[-1]
                if m_id:
                    machine_ids.add(m_id)
    for m_id in machine_ids:
        name = _fetch_machine_name(m_id, token)
        if name:
            machine_names[m_id] = name
    return machine_names


SEX = {1: "Female", 2: "Male"}


def _value(result) -> Optional[float]:
    if not result or result.hasValue in (None, ""):
        return None
    try:
        return float(result.hasValue)
    except (TypeError, ValueError):
        return None


def _value_text(result, decimals=None) -> str:
    value = _value(result)
    if value is None:
        return plain(result.hasValue) if result and result.hasValue not in (None, "") else DASH
    return number(value, decimals, trim=decimals is None)


def _count_text(value) -> str:
    """Farm Calendar keeps days in milk and lactation number as decimals ("140.00")."""
    try:
        return number(float(value), 0)
    except (TypeError, ValueError):
        return plain(value) or DASH


def _age(birthdate, today) -> str:
    if not birthdate:
        return ""
    months = (today.year - birthdate.year) * 12 + today.month - birthdate.month - (today.day < birthdate.day)
    if months < 0:
        return ""
    if months < 24:
        return count(months, "month")
    return f"{months // 12} years"


def _animal_label(animal: Animal) -> str:
    return plain(animal.name) or plain(animal.nationalID) or (animal.id or "").split(":")[-1]


def _species_text(animal: Animal) -> str:
    species = plain(animal.species).lower() if animal.breed else plain(animal.species)
    return " ".join(p for p in (plain(animal.breed), species) if p)


@dataclass
class _AnimalReport:
    """What every part of an animal report needs: the animals, their activities and milk recordings, the clock."""

    animals: list
    single: bool
    now: dt.datetime
    ctx: object
    clock: LocalTime
    today: dt.date
    machine_names: dict
    label_of: dict
    activities: list
    milk: list
    herd: list

    def local(self, value):
        """A time in the report's local time; None when there is none."""
        return self.clock(value) if value else None

    def machinery(self, refs) -> str:
        """The names of the machines used, else their ids, comma-separated."""
        names = []
        for ref in refs or []:
            m_id = (ref.get("@id") or "").split(":")[-1]
            names.append(self.machine_names.get(m_id) or m_id)
        return ", ".join(n for n in names if n)

    def done_milk(self) -> list:
        """The milk recordings already made (not planned), with their animals."""
        return [(a, m) for a, m in self.milk if not m.hasStartDatetime or m.hasStartDatetime <= self.now]

    def activity_row(self, act, animal=None) -> list:
        """A row of an activity table; with `animal`, it has an Animal column."""
        when = span(self.local(act.hasStartDatetime), self.local(act.hasEndDatetime), with_times=True)
        if act.hasStartDatetime and act.hasStartDatetime > self.now:
            when += "\nPlanned"
        what = f"**{plain(act.title) or DASH}**" + (f"\n{plain(act.details)}" if act.details else "")
        row = [when]
        if animal is not None:
            row.append(self.label_of.get(animal.id, DASH))
        row += [what, self.machinery(act.usesAgriculturalMachinery) or DASH, plain(act.responsibleAgent) or DASH]
        return row


def _activities_by_kind(animals, animal_activities_by_animal: dict, herd_activities: list) -> tuple[list, list, list]:
    """(activities, milk recordings, herd activities), each in time order.

    A herd activity also recorded for an animal is left out of the herd's.
    """
    activities, milk = [], []
    for animal in animals:
        for act in animal_activities_by_animal.get(animal.id, []):
            (milk if act.is_lactating else activities).append((animal, act))
    seen = {(act.id or "").split(":")[-1] for _, act in activities + milk}
    herd = [act for act in herd_activities if not act.hasAnimal and (act.id or "").split(":")[-1] not in seen]

    def start_key(item):
        act = item[1] if isinstance(item, tuple) else item
        return act.hasStartDatetime or dt.datetime.min.replace(tzinfo=dt.timezone.utc)

    activities.sort(key=start_key)
    milk.sort(key=start_key)
    herd.sort(key=start_key)
    return activities, milk, herd


def _animal_report(animals, token, animal_activities_by_animal, machine_names, herd_activities,
                   parcel_id) -> _AnimalReport:
    now = dt.datetime.now(dt.timezone.utc)
    parcel_ids = {_animal_parcel_id(a) for a in animals if _animal_parcel_id(a)}
    if not parcel_id and len(parcel_ids) == 1:
        parcel_id = next(iter(parcel_ids))
    ctx = load_parcel(parcel_id, token, geolocator, with_crops=False) if parcel_id else None
    clock = ctx.clock if ctx else LocalTime()
    label_of = {a.id: _animal_label(a) for a in animals}
    activities, milk, herd = _activities_by_kind(animals, animal_activities_by_animal, herd_activities)
    return _AnimalReport(animals, len(animals) == 1, now, ctx, clock, clock.today(), machine_names, label_of,
                         activities, milk, herd)


def _title(pdf: ReportPDF, r: _AnimalReport, period: str) -> None:
    ctx, clock = r.ctx, r.clock
    if r.single:
        an = r.animals[0]
        title = _animal_label(an) + (f" ({plain(an.nationalID)})" if an.nationalID and an.name else "")
        subtitle = "  ·  ".join(p for p in (_species_text(an), ctx.subtitle if ctx else "") if p)
        pdf.title_block(title, subtitle, [f"Activities: {period[0].lower()}{period[1:]}. Times are {clock.label}."])
    else:
        title = ctx.title if ctx else "All animals"
        pdf.title_block(title, ctx.subtitle if ctx else "", [f"Activities: {period[0].lower()}{period[1:]}. "
                                                              f"Times are {clock.label}."])


def _single_animal_tiles(r: _AnimalReport, period: str) -> list:
    an = r.animals[0]
    done_milk = r.done_milk()
    tiles = [("Born", day(an.birthdate) if an.birthdate else DASH, _age(an.birthdate, r.today)),
             ("Sex", SEX.get(an.sex, "Not recorded"), "castrated" if an.isCastrated else "")]
    if done_milk:
        last = done_milk[-1][1]
        tiles.append(("Lactation", _count_text(last.hasLactationNumber),
                      f"{_count_text(last.hasDaysInMilk)} days in milk" if last.hasDaysInMilk else ""))
        unit = unit_text(last.hasMilkYield.unit) if last.hasMilkYield else ''
        tiles.append(("Latest milk yield", f"{_value_text(last.hasMilkYield)} {unit}".strip(),
                      day(r.local(last.hasStartDatetime))))
    else:
        tiles.append(("Activities", str(len(r.activities)), period))
    return tiles


def _herd_tiles(r: _AnimalReport) -> list:
    animals, done_milk = r.animals, r.done_milk()
    species = {}
    for a in animals:
        species[plain(a.species) or "Other"] = species.get(plain(a.species) or "Other", 0) + 1
    by_count = sorted(species.items(), key=lambda kv: -kv[1])
    tiles = [("Animals", str(len(animals)), ", ".join(f"{n} {s.lower()}" for s, n in by_count))]
    groups = {a.isMemberOfAnimalGroup.hasName for a in animals
              if a.isMemberOfAnimalGroup and a.isMemberOfAnimalGroup.hasName}
    tiles.append(("Groups", str(len(groups)), ", ".join(sorted(groups))))
    tiles.append(("Milk recordings", str(len(done_milk)),
                  f"{len({a.id for a, _ in done_milk})} animals" if done_milk else ""))
    yields = [_value(m.hasMilkYield) for _, m in done_milk if _value(m.hasMilkYield) is not None]
    if yields:
        unit = next(unit_text(m.hasMilkYield.unit) for _, m in done_milk if m.hasMilkYield)
        tiles.append(("Average milk yield", f"{number(sum(yields) / len(yields))} {unit}", "over all recordings"))
    else:
        tiles.append(("Activities", str(len(r.activities) + len(r.herd)), "recorded in this period"))
    return tiles


def _milk_chart(pdf: ReportPDF, r: _AnimalReport) -> None:
    """Average milk yield per recording day (herd) or per recording (one animal), with three days or more."""
    done_milk = r.done_milk()
    by_day = {}
    for _, m in done_milk:
        value = _value(m.hasMilkYield)
        if value is not None and m.hasStartDatetime:
            by_day.setdefault(r.local(m.hasStartDatetime).date(), []).append(value)
    if len(by_day) >= 3:
        unit = next(unit_text(m.hasMilkYield.unit) for _, m in done_milk if m.hasMilkYield)
        points = [(dt.datetime.combine(d, dt.time(12)), sum(v) / len(v)) for d, v in sorted(by_day.items())]
        pdf.heading("Milk yield" if r.single else "Average milk yield per recording day", needs=64)
        y = pdf.get_y()
        pdf.image(line_chart(points, unit, kind="milk"), x=LEFT, y=y, w=CONTENT_WIDTH)
        pdf.set_y(y + 52 + 5)


def _the_animal(pdf: ReportPDF, r: _AnimalReport) -> None:
    an, today = r.animals[0], r.today
    facts = [
        ("Name", plain(an.name)), ("Identification number", plain(an.nationalID)),
        ("Species and breed", _species_text(an)), ("Group", plain(an.isMemberOfAnimalGroup.hasName)
                                                   if an.isMemberOfAnimalGroup else ""),
        ("Born", f"{day_long(an.birthdate)} ({_age(an.birthdate, today)})" if an.birthdate else ""),
        ("Sex", SEX.get(an.sex, "") + (", castrated" if an.isCastrated and SEX.get(an.sex) else "")),
        ("No longer on the farm since", day_long(an.invalidatedAtTime) if an.invalidatedAtTime else ""),
        ("Notes", plain(an.description)),
    ]
    pdf.heading("The animal", needs=50)
    top = pdf.get_y()
    filled = [f for f in facts if f[1]]
    half = (len(filled) + 1) // 2
    pdf.set_y(max(pdf.facts(filled[:half], x=LEFT, y=top, w=86), pdf.facts(filled[half:], x=110, y=top, w=84)) + 3)


def _herd_table(pdf: ReportPDF, r: _AnimalReport) -> None:
    today = r.today
    rows = []
    def group_then_name(a):
        return (plain(a.isMemberOfAnimalGroup.hasName) if a.isMemberOfAnimalGroup else "", _animal_label(a))

    for a in sorted(r.animals, key=group_then_name):
        age = f"\n{_age(a.birthdate, today)}" if _age(a.birthdate, today) else ""
        rows.append([f"**{_animal_label(a)}**" + (f"\n{plain(a.nationalID)}" if a.nationalID and a.name else ""),
                     _species_text(a) or DASH,
                     SEX.get(a.sex, DASH) + (", castrated" if a.isCastrated and SEX.get(a.sex) else ""),
                     (day(a.birthdate) + age) if a.birthdate else DASH,
                     plain(a.isMemberOfAnimalGroup.hasName) if a.isMemberOfAnimalGroup else DASH])
    widths = (48, 44, 22, 28, 36)
    pdf.section("Animals", "animals", count(len(rows), "animal"), needs=pdf.needs_for(rows, widths))
    pdf.data_table(["Animal", "Species and breed", "Sex", "Born", "Group"], rows, widths,
                   ("LEFT", "LEFT", "LEFT", "LEFT", "LEFT"))


def _herd_activities(pdf: ReportPDF, r: _AnimalReport) -> None:
    rows = [r.activity_row(act) for act in r.herd]
    widths = (28, 82, 30, 38)
    pdf.section("Herd activities", "animals", count(len(rows), "activity", "activities"),
                needs=pdf.needs_for(rows, widths))
    pdf.data_table(["Date and time", "Activity", "Machinery", "Done by"], rows, widths,
                   ("LEFT", "LEFT", "LEFT", "LEFT"))


def _animal_activities(pdf: ReportPDF, r: _AnimalReport) -> None:
    single = r.single
    rows = [r.activity_row(act, None if single else animal) for animal, act in r.activities]
    widths = (28, 82, 30, 38) if single else (26, 28, 64, 26, 34)
    headings = ["Date and time", "Activity", "Machinery", "Done by"] if single else \
        ["Date and time", "Animal", "Activity", "Machinery", "Done by"]
    pdf.section("Activities" if single else "Animal activities", "animals",
                count(len(rows), "activity", "activities") if rows else "", needs=pdf.needs_for(rows, widths))
    if rows:
        pdf.data_table(headings, rows, widths, ["LEFT"] * len(widths))
    else:
        pdf.nothing("No activities were recorded for " + ("this animal" if single else "these animals")
                    + " in this period.")


def _milk_row(r: _AnimalReport, animal, m) -> list:
    when = day(r.local(m.hasStartDatetime)) + ("\nPlanned" if m.hasStartDatetime and m.hasStartDatetime > r.now else "")
    row = [when] if r.single else [when, r.label_of.get(animal.id, DASH)]
    row += [_count_text(m.hasDaysInMilk) if m.hasDaysInMilk else DASH,
            _count_text(m.hasLactationNumber) if m.hasLactationNumber else DASH,
            f"**{_value_text(m.hasMilkYield, 1)}**" if m.hasMilkYield else DASH,
            _value_text(m.hasFat, 2) if m.hasFat else DASH, _value_text(m.hasProtein, 2) if m.hasProtein else DASH,
            _value_text(m.hasRCS, 0) if m.hasRCS else DASH, _value_text(m.hasUrea, 1) if m.hasUrea else DASH]
    return row


def _milk_headings(milk: list, single: bool) -> list:
    """The milk table's headings, each with the unit its first recording gives (else the usual one)."""
    units = {}
    for _, m in milk:
        for key, field in (("yield", m.hasMilkYield), ("fat", m.hasFat), ("protein", m.hasProtein),
                           ("cells", m.hasRCS), ("urea", m.hasUrea)):
            if field and field.unit and key not in units:
                units[key] = unit_text(field.unit).replace(" cells/", "/")
    return (["Date"] if single else ["Date", "Animal"]) + [
        "Days in milk", "Lactation", f"Milk ({units.get('yield', 'kg/day')})", f"Fat ({units.get('fat', '%')})",
        f"Protein ({units.get('protein', '%')})", f"Cells ({units.get('cells', '×1000/mL')})",
        f"Urea ({units.get('urea', 'mg/dL')})"]


def _milk_recording(pdf: ReportPDF, r: _AnimalReport) -> None:
    single, milk = r.single, r.milk
    rows = [_milk_row(r, animal, m) for animal, m in milk]
    headings = _milk_headings(milk, single)
    widths = (26, 18, 18, 24, 18, 20, 30, 24) if single else (22, 28, 15, 16, 20, 15, 18, 26, 18)
    pdf.section("Milk recording", "milk", count(len(rows), "recording") if rows else "",
                needs=pdf.needs_for(rows, widths))
    if rows:
        pdf.data_table(headings, rows, widths, ["LEFT"] * (1 if single else 2) + ["RIGHT"] * 7, font_size=8.4)
        controls = sorted({plain(m.hasControl) for _, m in milk if m.hasControl})
        if controls:
            pdf.note("Recording method: " + "; ".join(controls) + ".")
    else:
        pdf.nothing("No milk recordings in this period.")


def create_pdf_from_animals(
    animals: List[Animal],
    token: dict[str, str],
    animal_activities_by_animal: dict[str, List[AnimalActivity]] = None,
    machine_names: dict[str, str] = None,
    from_date=None,
    to_date=None,
    herd_activities: List[AnimalActivity] = None,
    parcel_id: str = None,
    report_id: str = None,
):
    """The animal report: a herd on a parcel, or one animal, with their activities and milk recordings."""
    r = _animal_report(animals, token, animal_activities_by_animal or {}, machine_names or {}, herd_activities or [],
                       parcel_id)
    pdf = ReportPDF("Animal record" if r.single else "Animal report", report_id=report_id, created=r.today)
    pdf.add_page()
    period = period_text(from_date, to_date, today=r.today)
    _title(pdf, r, period)
    pdf.key_figures(_single_animal_tiles(r, period) if r.single else _herd_tiles(r))
    _milk_chart(pdf, r)
    if r.single:
        _the_animal(pdf, r)
    if r.ctx:
        farm_and_parcel(pdf, r.ctx, heading="Where the animals are" if not r.single else "Where the animal is")
    if not r.single:
        _herd_table(pdf, r)
    if r.herd:
        _herd_activities(pdf, r)
    _animal_activities(pdf, r)
    _milk_recording(pdf, r)

    pdf.ln(3)
    pdf.paragraph("About this report: it lists what was recorded in OpenAgri's farm calendar. Check the records "
                  "with the people who did the work before relying on them.", size=7.6, color=(80, 91, 102))
    return pdf


def process_animal_data(
    token: dict[str, str],
    pdf_file_name: str,
    params: dict | None = None,
    data=None,
    from_date: datetime.date = None,
    to_date: datetime.date = None,
    farm_animal_id: str = None,
) -> None:
    """Process animal data and generate PDF report.

    The animals are the one farm_animal_id, the Farm Calendar list matching `params`
    (parcel, animal_group, name, status), or the uploaded `data`. The parcel in `params`
    applies to all three. from_date and to_date (both included) limit the activities.
    """
    params = dict(params or {})
    parcel_filter = params.get("parcel")

    if farm_animal_id:
        animal = make_get_request(
            url=f'{settings.REPORTING_FARMCALENDAR_BASE_URL}{settings.REPORTING_FARMCALENDAR_URLS["animals"]}{farm_animal_id}/',
            token=token,
            params={"format": "json"},
        )
        if not animal:
            raise HTTPException(
                status_code=422,
                detail=f"Couldn't read farm animal {farm_animal_id} from Farm Calendar; it may have been deleted.",
            )
        json_data = [animal]

    elif not data:
        # FarmAnimals has no date filters; the dates apply to the activities below.
        params["format"] = "json"
        json_data = make_get_request(
            url=f'{settings.REPORTING_FARMCALENDAR_BASE_URL}{settings.REPORTING_FARMCALENDAR_URLS["animals"]}',
            token=token,
            params=params,
        )
        if json_data is None:
            raise HTTPException(
                status_code=500,
                detail="Couldn't read the farm animals from Farm Calendar. Please try again later.",
            )

    else:
        try:
            json_data = json.loads(data).get("@graph")
        except (ValueError, AttributeError):
            raise HTTPException(
                status_code=422,
                detail='The uploaded file must be JSON-LD with the animals in "@graph".',
            ) from None

    if json_data:
        animals = parse_animal_data(json_data)
        if animals is None:
            raise HTTPException(
                status_code=422,
                detail="The farm animal records could not be read; some required fields are missing or invalid.",
            )
    else:
        animals = []

    if parcel_filter:
        on_parcel = [an for an in animals if _animal_parcel_id(an) == str(parcel_filter)]
        if farm_animal_id and not on_parcel:
            raise HTTPException(
                status_code=422,
                detail=f"Farm animal {farm_animal_id} is not on parcel {parcel_filter}.",
            )
        animals = on_parcel

    animal_activities_by_animal: dict[str, list] = {}
    if animals and settings.REPORTING_USING_GATEKEEPER:
        activity_params = {"format": "json"}
        decode_dates_filters(activity_params, from_date, to_date)
        for an in animals:
            raw_animal_id = (
                farm_animal_id if farm_animal_id else an.id.split(":")[-1] if an.id else None
            )
            raw_activities = _fetch_animal_activities(raw_animal_id, token, activity_params)
            parsed_activities = []
            for item in raw_activities:
                try:
                    parsed_activities.append(AnimalActivity.model_validate(item))
                except Exception:
                    logger.exception(f"Error parsing an animal activity for animal {an.id}")
            animal_activities_by_animal[an.id] = parsed_activities

    herd_activities = []
    if parcel_filter and not farm_animal_id and animals and settings.REPORTING_USING_GATEKEEPER:
        # Activities for the whole herd (no single animal), e.g. a vet visit, are recorded on the parcel.
        herd_params = {"format": "json", "parcel": parcel_filter}
        decode_dates_filters(herd_params, from_date, to_date)
        found = make_get_request(
            url=f'{settings.REPORTING_FARMCALENDAR_BASE_URL}{settings.REPORTING_FARMCALENDAR_URLS["animal_activities"]}',
            token=token,
            params=herd_params,
        )
        for item in found if isinstance(found, list) else []:
            if isinstance(item, dict) and not item.get("hasAnimal"):
                try:
                    herd_activities.append(AnimalActivity.model_validate(item))
                except Exception:
                    logger.exception("Error parsing a herd activity")
    animal_activities_by_animal["__herd__"] = herd_activities

    machine_names = _collect_machine_names(animal_activities_by_animal, token)
    del animal_activities_by_animal["__herd__"]

    try:
        anima_pdf = create_pdf_from_animals(
            animals, token, animal_activities_by_animal, machine_names,
            from_date=from_date, to_date=to_date, herd_activities=herd_activities,
            parcel_id=parcel_filter, report_id=pdf_file_name.split("/")[-1],
        )
    except Exception as e:
        raise HTTPException(
            status_code=500, detail="PDF generation of the animal report failed."
        ) from e


    pdf_dir = f"{settings.PDF_DIRECTORY}{pdf_file_name}"
    os.makedirs(os.path.dirname(f"{pdf_dir}.pdf"), exist_ok=True)
    anima_pdf.output(f"{pdf_dir}.pdf")
    notify_stress_test_callback(pdf_file_name)
