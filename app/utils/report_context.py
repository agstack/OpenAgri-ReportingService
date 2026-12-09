"""What the reports need to know besides the records themselves, read once per report from Farm Calendar.

The parcel and its farm, where it is (so times can be shown in local time), and names for the products,
machines, parcels, crops and animals that records only refer to by id.
"""
import logging
from dataclasses import dataclass, field
from typing import Optional

from geopy.geocoders import Nominatim

from core import settings
from utils.json_handler import make_get_request
from utils.parcel_image import draw_parcel_map
from utils.report_style import (
    LEFT, LocalTime, DASH, hectares_text, tidy_registry_text, ReportPDF,
)

logger = logging.getLogger(__name__)

# Finds a parcel's place, postcode and country (for local times) from its point; one for all reports.
geolocator = Nominatim(user_agent="reporting_open_agri_app", timeout=5)

# English country names Farm Calendar addresses may use, for when the map lookup gives no country code.
COUNTRY_CODES = {
    "albania": "al", "austria": "at", "belgium": "be", "bosnia and herzegovina": "ba", "bulgaria": "bg",
    "croatia": "hr", "cyprus": "cy", "czechia": "cz", "czech republic": "cz", "denmark": "dk", "estonia": "ee",
    "finland": "fi", "france": "fr", "germany": "de", "greece": "gr", "hellas": "gr", "hungary": "hu",
    "ireland": "ie", "italy": "it", "italia": "it", "latvia": "lv", "lithuania": "lt", "luxembourg": "lu",
    "malta": "mt", "montenegro": "me", "netherlands": "nl", "north macedonia": "mk", "norway": "no",
    "poland": "pl", "portugal": "pt", "romania": "ro", "serbia": "rs", "slovakia": "sk", "slovenia": "si",
    "spain": "es", "sweden": "se", "switzerland": "ch", "turkey": "tr", "ukraine": "ua", "united kingdom": "gb",
    "belgique": "be", "belgië": "be", "españa": "es", "ελλάδα": "gr", "srbija": "rs",
}


def ref_id(ref) -> Optional[str]:
    """The record id at the end of a reference ({"@id": "urn:farmcalendar:Fertilizer:<id>"} or the urn)."""
    if isinstance(ref, dict):
        ref = ref.get("@id") or ref.get("id")
    if not ref:
        return None
    return str(ref).split(":")[-1] or None


def fc_url(key: str, record_id: Optional[str] = None) -> str:
    """The address of a Farm Calendar list, or of one of its records, through GateKeeper."""
    url = f"{settings.REPORTING_FARMCALENDAR_BASE_URL}{settings.REPORTING_FARMCALENDAR_URLS[key]}"
    return f"{url}{record_id}/" if record_id else url


def fc_list(key: str, token, params: dict) -> list:
    """A Farm Calendar list, or [] when it can't be read (e.g. an older Farm Calendar without that list)."""
    result = make_get_request(url=fc_url(key), token=token, params={"format": "json", **params})
    return result if isinstance(result, list) else []


def _number(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


@dataclass
class ParcelContext:
    """The parcel a report is about, its farm and where it is, read once from Farm Calendar."""
    parcel_id: str
    identifier: str = ""
    area_m2: float = 0.0
    lat: Optional[float] = None
    lon: Optional[float] = None
    wkt: Optional[str] = None
    land_use: str = ""
    notes: str = ""
    farm_name: str = ""
    farm_description: str = ""
    administrator: str = ""
    contact: str = ""
    vat: str = ""
    telephone: str = ""
    place: str = ""
    postcode: str = ""
    country: str = ""
    country_code: str = ""
    crops: list = field(default_factory=list)

    @property
    def hectares(self) -> float:
        """The parcel's area in hectares; 0 when unknown."""
        return self.area_m2 / 10000 if self.area_m2 > 0 else 0.0

    @property
    def clock(self) -> LocalTime:
        """Local time at the parcel, from its country."""
        return LocalTime(self.country_code, self.country)

    @property
    def title(self) -> str:
        """The parcel's identifier, for a report's title."""
        return self.identifier or "Parcel"

    @property
    def subtitle(self) -> str:
        """The farm and the place, for a report's subtitle."""
        return "  ·  ".join(p for p in (self.farm_name, self.place) if p)

    def crop_text(self) -> str:
        """The parcel's crops with their varieties, comma-separated."""
        names = []
        for crop in self.crops:
            species = crop.get("cropSpecies") or {}
            name = crop.get("name") or species.get("name") or ""
            variety = species.get("variety")
            names.append(f"{name} ({variety})" if variety and variety.lower() not in name.lower() else name)
        return ", ".join(n for n in names if n)

    def facts(self) -> list:
        """(label, value) pairs for the Farm and parcel section; empty values are left out there."""
        location = ", ".join(p for p in (self.place, self.postcode) if p)
        centre = (f"{abs(self.lat):.5f}° {'N' if self.lat >= 0 else 'S'}, "
                  f"{abs(self.lon):.5f}° {'E' if self.lon >= 0 else 'W'}") if self.lat and self.lon else ""
        crops = []
        for crop in self.crops:
            species = crop.get("cropSpecies") or {}
            name = crop.get("name") or species.get("name") or ""
            variety = species.get("variety")
            text = f"{name} ({variety})" if variety and variety.lower() not in name.lower() else name
            if crop.get("growth_stage"):
                text += f", last recorded stage {crop['growth_stage']}"
            crops.append(text)
        return [
            ("Farm", self.farm_name),
            ("Location", location),
            ("Administrator", self.administrator),
            ("Contact person", self.contact),
            ("Telephone", self.telephone),
            ("VAT number", self.vat),
            ("Parcel area", f"{hectares_text(self.area_m2)} ({self.area_m2:,.0f} m²)" if self.area_m2 else ""),
            ("Land use", self.land_use),
            ("Parcel centre", centre),
            ("Crop" if len(crops) < 2 else "Crops", "; ".join(c for c in crops if c)),
            ("About the parcel", self.notes),
        ]


def load_parcel(parcel_id: Optional[str], token, geolocator=None, with_crops: bool = True) -> Optional[ParcelContext]:
    """The parcel, its farm and its place; None when the parcel can't be read."""
    if not parcel_id or not settings.REPORTING_USING_GATEKEEPER:
        return None
    parcel = make_get_request(url=fc_url("parcel", parcel_id), token=token, params={"format": "json"})
    if not isinstance(parcel, dict):
        return None
    location = parcel.get("location") or {}
    ctx = ParcelContext(
        parcel_id=parcel_id,
        identifier=parcel.get("identifier") or "",
        area_m2=_number(parcel.get("area")),
        lat=location.get("lat"),
        lon=location.get("long"),
        wkt=(parcel.get("hasGeometry") or {}).get("asWKT") or None,
        land_use=parcel.get("category") or "",
        notes=parcel.get("description") or "",
    )
    farm_id = ref_id(parcel.get("farm"))
    farm = make_get_request(url=fc_url("farm", farm_id), token=token, params={"format": "json"}) if farm_id else None
    address = {}
    if isinstance(farm, dict):
        contact = farm.get("contactPerson") or {}
        address = farm.get("address") or {}
        ctx.farm_name = farm.get("name") or ""
        ctx.farm_description = farm.get("description") or ""
        ctx.administrator = farm.get("administrator") or ""
        ctx.contact = " ".join(p for p in (contact.get("firstname"), contact.get("lastname")) if p)
        ctx.vat = farm.get("vatID") or ""
        ctx.telephone = farm.get("telephone") or ""
        parts = []
        for key in ("municipality", "addressArea", "adminUnitL2", "adminUnitL1"):
            value = (address.get(key) or "").strip()
            if value and value.lower() not in (p.lower() for p in parts):
                parts.append(value)
        ctx.place = ", ".join(parts)
        ctx.country = (address.get("adminUnitL1") or "").strip()

    if geolocator and ctx.lat and ctx.lon:
        try:
            found = geolocator.reverse(f"{ctx.lat}, {ctx.lon}", language="en")
            details = (found.raw or {}).get("address", {}) if found else {}
            ctx.country_code = (details.get("country_code") or "").lower()
            ctx.postcode = (details.get("postcode") or "").replace(" ", "\u00a0")  # "240 15" stays on one line
            if not ctx.country:
                ctx.country = details.get("country") or ""
            if not ctx.place:
                town = next((details.get(k) for k in ("village", "town", "city", "municipality", "hamlet")
                             if details.get(k)), "")
                ctx.place = ", ".join(p for p in (town, details.get("county"), details.get("state"),
                                                  details.get("country")) if p)
        except Exception as e:
            logger.info(f"Reverse geocoding failed, the report goes without it: {e}", exc_info=True)
    if not ctx.country_code and ctx.country:
        ctx.country_code = COUNTRY_CODES.get(ctx.country.lower(), "")

    if with_crops:
        for crop_ref in parcel.get("hasAgriCrop") or []:
            crop_id = ref_id(crop_ref)
            crop = (make_get_request(url=fc_url("crops", crop_id), token=token, params={"format": "json"})
                    if crop_id else None)
            if isinstance(crop, dict):
                ctx.crops.append(crop)
    return ctx


class Names:
    """Names for records that others only refer to by id, each looked up once per report."""

    def __init__(self, token):
        self.token = token
        self._cache: dict = {}

    def _record(self, key: str, ref) -> dict:
        record_id = ref_id(ref)
        if not record_id or not settings.REPORTING_USING_GATEKEEPER:
            return {}
        if (key, record_id) not in self._cache:
            found = make_get_request(url=fc_url(key, record_id), token=self.token, params={"format": "json"})
            self._cache[(key, record_id)] = found if isinstance(found, dict) else {}
        return self._cache[(key, record_id)]

    def product(self, key: str, ref) -> tuple[str, str]:
        """(commercial name, what it is) for a pesticide ("pest") or fertiliser ("fertilizers")."""
        record = self._record(key, ref)
        name = record.get("hasCommercialName") or record.get("name") or ""
        if not name and isinstance(ref, dict):
            name = ref.get("name") or ""
        return name, tidy_registry_text(record.get("hasActiveSubstance"))

    def machine(self, ref) -> str:
        """A machine's name, else its id."""
        record = self._record("machines", ref)
        return record.get("name") or ref_id(ref) or ""

    def machines(self, refs) -> str:
        """The names of several machines, comma-separated."""
        return ", ".join(n for n in (self.machine(r) for r in (refs or [])) if n)

    def parcel(self, ref) -> str:
        """A parcel's identifier, else its id."""
        record = self._record("parcel", ref)
        return record.get("identifier") or ref_id(ref) or ""

    def parcel_clock(self, ref) -> LocalTime:
        """Local time at a parcel, from the country in its farm's address (UTC when unknown)."""
        farm = self._record("farm", self._record("parcel", ref).get("farm"))
        country = ((farm.get("address") or {}).get("adminUnitL1") or "").strip()
        return LocalTime(COUNTRY_CODES.get(country.lower(), ""), country)

    def crop(self, ref) -> str:
        """A crop's name with its variety."""
        record = self._record("crops", ref)
        species = record.get("cropSpecies") or {}
        name = record.get("name") or species.get("name") or ""
        variety = species.get("variety")
        return f"{name} ({variety})" if name and variety and variety.lower() not in name.lower() else name

    def animal(self, ref) -> str:
        """An animal's name with its identification number, else its id."""
        record = self._record("animals", ref)
        return " ".join(p for p in (record.get("name"), f"({record['nationalID']})" if record.get("nationalID") else "")
                        if p) or ref_id(ref) or ""


def farm_and_parcel(pdf: ReportPDF, ctx: ParcelContext, heading: str = "Farm and parcel",
                    map_width: float = 84) -> None:
    """The parcel's facts on the left and its map on the right."""
    pdf.keep_space(70)
    pdf.heading(heading)
    top = pdf.get_y()
    bottom = pdf.facts(ctx.facts(), x=LEFT, y=top, w=86)
    map_h = draw_parcel_map(pdf, ctx.wkt, ctx.lat, ctx.lon, x=210 - 16 - map_width, y=top, w=map_width)
    pdf.set_y(max(bottom, top + map_h) + 4)


def irrigation_system_text(value) -> str:
    """'centre_pivot' -> 'Centre pivot'; a system record -> its name."""
    if isinstance(value, dict):
        value = value.get("name") or ref_id(value)
    if not value:
        return DASH
    return str(value).replace("_", " ").strip().capitalize()
