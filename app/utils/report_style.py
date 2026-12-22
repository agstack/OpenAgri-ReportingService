"""The look shared by every PDF report.

Lato fonts, the dashboard's colours, the page header and footer, a title block, key figures, section titles,
tables, notes, a season timeline, and the date and number formats. Colours follow the dashboard
(OpenAgri-UserDashboard, src/theme/colors.tsx).
"""
import datetime as dt
import logging
import math
import os
import re
from typing import Optional, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fpdf import FPDF
from fpdf.enums import TableBordersLayout, TableCellFillMode, XPos, YPos
from fpdf.fonts import FontFace

from core import settings

logger = logging.getLogger(__name__)

FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")

# Dashboard theme
TEXT = (27, 35, 43)
MUTED = (80, 91, 102)
PRIMARY = (43, 100, 168)
DARK = (31, 76, 130)
LIGHT = (230, 238, 248)
ACCENT = (200, 204, 39)  # logo lime: marks only, never text
DIVIDER = (217, 221, 213)
SUBTLE = (240, 242, 237)
TINT = (248, 249, 247)

# One colour per kind of record, used in the timeline and next to section titles.
KIND_COLOURS = {
    "season": (31, 76, 130),
    "sowing": (107, 128, 35),
    "harvest": (176, 128, 20),
    "protection": (142, 68, 140),
    "fertilisation": (43, 100, 168),
    "irrigation": (0, 131, 143),
    "observation": (110, 118, 126),
    "compost": (121, 85, 61),
    "animals": (156, 90, 38),
    "milk": (43, 100, 168),
    "place": (31, 76, 130),
}

LEFT = 16
RIGHT = 16
CONTENT_WIDTH = 210 - LEFT - RIGHT
BOTTOM_MARGIN = 24
SANS = "Lato"
SEMIBOLD = "LatoSemibold"
DASH = "—"
BLANK = "\u00a0"  # a cell left empty on purpose (e.g. under a date the row above already gives)

FUNDING_TEXT = (
    "OpenAgri has received funding from the EU's Horizon Europe research and innovation programme under Grant "
    "Agreement no. 101134083. This output reflects only the author's view and the European Commission cannot be "
    "held responsible for any use that may be made of the information contained therein."
)

MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
MONTHS_LONG = "January February March April May June July August September October November December".split()

# Time zone per country (ISO 3166 code from the parcel's reverse-geocoded address), so that reports show
# the times people worked at. Elsewhere, times stay in UTC and the report says so.
COUNTRY_TIME_ZONES = {
    "al": "Europe/Tirane", "at": "Europe/Vienna", "ba": "Europe/Sarajevo", "be": "Europe/Brussels",
    "bg": "Europe/Sofia", "ch": "Europe/Zurich", "cy": "Asia/Nicosia", "cz": "Europe/Prague",
    "de": "Europe/Berlin", "dk": "Europe/Copenhagen", "ee": "Europe/Tallinn", "es": "Europe/Madrid",
    "fi": "Europe/Helsinki", "fr": "Europe/Paris", "gb": "Europe/London", "gr": "Europe/Athens",
    "hr": "Europe/Zagreb", "hu": "Europe/Budapest", "ie": "Europe/Dublin", "it": "Europe/Rome",
    "lt": "Europe/Vilnius", "lu": "Europe/Luxembourg", "lv": "Europe/Riga", "me": "Europe/Podgorica",
    "mk": "Europe/Skopje", "mt": "Europe/Malta", "nl": "Europe/Amsterdam", "no": "Europe/Oslo",
    "pl": "Europe/Warsaw", "pt": "Europe/Lisbon", "ro": "Europe/Bucharest", "rs": "Europe/Belgrade",
    "se": "Europe/Stockholm", "si": "Europe/Ljubljana", "sk": "Europe/Bratislava", "tr": "Europe/Istanbul",
    "ua": "Europe/Kyiv",
}


# --------------------------------------------------------------------------- dates, times and numbers


class LocalTime:
    """Converts the API's UTC times to the parcel's local time, and names that time for the report."""

    def __init__(self, country_code: Optional[str] = None, country: Optional[str] = None):
        zone_name = COUNTRY_TIME_ZONES.get((country_code or "").lower())
        self.tz = dt.timezone.utc
        self.label = "UTC"
        if zone_name:
            try:
                self.tz = ZoneInfo(zone_name)
                self.label = f"local time in {country}" if country else "local time"
            except ZoneInfoNotFoundError:
                pass

    def today(self) -> dt.date:
        """Today's date where the parcel is (the server runs on UTC)."""
        return dt.datetime.now(self.tz).date()

    def __call__(self, value):
        """A time converted to this local time; None when there is none."""
        if value is None or not isinstance(value, dt.datetime):
            return value
        if value.tzinfo is None:
            value = value.replace(tzinfo=dt.timezone.utc)
        return value.astimezone(self.tz)


def as_datetime(value) -> Optional[dt.datetime]:
    """An API date-time ("2026-04-10T06:30:00Z") or a datetime; None when missing or unreadable."""
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        return value
    if isinstance(value, dt.date):
        return dt.datetime(value.year, value.month, value.day, tzinfo=dt.timezone.utc)
    try:
        return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        # An unreadable date is shown as missing; the record itself is still listed.
        logger.debug("Unreadable date-time %r", value)
        return None


def day(value) -> str:
    """A date such as 4 Dec 2026."""
    if value is None:
        return DASH
    return f"{value.day} {MONTHS[value.month - 1]} {value.year}"


def day_long(value) -> str:
    """A date such as 4 December 2026."""
    if value is None:
        return DASH
    return f"{value.day} {MONTHS_LONG[value.month - 1]} {value.year}"


def span(start, end=None, with_times: bool = False) -> str:
    """'20 Nov 2025' (with '07:30–10:30' on a second line when asked), '2–3 Dec 2025', '28 Nov – 3 Dec 2025'."""
    if start is None:
        return day(end) if end else DASH
    if end is None or end.date() == start.date():
        text = day(start)
        if with_times and isinstance(start, dt.datetime):
            text += f"\n{start:%H:%M}" + (f"–{end:%H:%M}" if end is not None and end != start else "")
        return text
    if end < start:
        return day(start)
    if (start.year, start.month) == (end.year, end.month):
        return f"{start.day}–{end.day} {MONTHS[end.month - 1]} {end.year}"
    if start.year == end.year:
        return f"{start.day} {MONTHS[start.month - 1]} – {end.day} {MONTHS[end.month - 1]} {end.year}"
    return f"{day(start)} – {day(end)}"


def period_text(from_date=None, to_date=None, today: Optional[dt.date] = None) -> str:
    """The period a report covers, in words."""
    if from_date and to_date:
        return f"Records from {day_long(from_date)} to {day_long(to_date)}"
    if from_date:
        return f"Records from {day_long(from_date)} to {day_long(today or dt.date.today())}"
    if to_date:
        return f"All records up to {day_long(to_date)}"
    return f"All records up to {day_long(today or dt.date.today())}"


def number(value, decimals: Optional[int] = None, trim: bool = True) -> str:
    """1,234 / 13 / 4.3 / 0.25: few decimals, none when they add nothing."""
    if value is None:
        return DASH
    try:
        value = float(value)
    except (TypeError, ValueError):
        return str(value)
    if decimals is None:
        size = abs(value)
        decimals = 0 if size >= 1000 else 1 if size >= 1 else 2
    text = f"{value:,.{decimals}f}"
    if trim and "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def duration_text(seconds: Optional[float]) -> str:
    """How long something took, to the minute: 45 min / 3 h / 2 h 30 min / 142 h."""
    if seconds is None or seconds < 0:
        return DASH
    minutes = round(seconds / 60)
    hours, minutes = divmod(minutes, 60)
    if not hours:
        return f"{minutes} min"
    return f"{hours:,} h" + (f" {minutes} min" if minutes else "")


def unit_text(unit: Optional[str]) -> str:
    """How a unit is printed: m3/hectare -> m³/ha."""
    if not unit:
        return ""
    unit = str(unit).strip()
    unit = re.sub(r"/\s*hectares?$", "/ha", unit, flags=re.IGNORECASE)
    return unit.replace("m3", "m³").replace("m2", "m²")


def amount(value, unit: Optional[str] = None) -> str:
    """A number with its unit, such as "250 m³/ha"."""
    if value is None or value == "":
        return DASH
    text = number(value)
    return f"{text} {unit_text(unit)}".strip()


def per_hectare(unit: Optional[str]) -> bool:
    """Whether a unit is per hectare."""
    return bool(unit) and bool(re.search(r"/\s*(ha|hectares?)$", str(unit).strip(), flags=re.IGNORECASE))


def water_m3(value, unit, hectares) -> tuple[Optional[float], Optional[float]]:
    """(m³ per hectare, m³ on the whole field) for an irrigation amount, as far as the units allow.

    The irrigation report and the field notebook both total water with this, so a season recorded in mm counts
    the same in both.
    """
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


def field_total(value, unit: Optional[str], hectares: Optional[float]) -> Optional[str]:
    """A per-hectare amount over the whole field: 3 l/ha on 4.32 ha -> '13 l'. None when it doesn't apply."""
    if value is None or not hectares or not per_hectare(unit):
        return None
    try:
        total = float(value) * hectares
    except (TypeError, ValueError):
        return None
    base = re.sub(r"/\s*(ha|hectares?)$", "", str(unit).strip(), flags=re.IGNORECASE)
    return f"{number(total)} {unit_text(base)}".strip()


def tidy_registry_text(text: Optional[str]) -> str:
    """Registry texts in capitals ('GLYPHOSATE') or with a legal prefix ('All. 1.2.1.17 - Urea')."""
    text = (text or "").strip()
    if not text or text.lower() in ("n/d", "n/a", "none", "-"):
        return ""
    text = re.sub(r"^All\.\s*[\d.]+\s*-\s*", "", text)
    if " - " in text:
        text = text.split(" - ", 1)[1]
    return text.capitalize() if text.isupper() else text


def count(n: int, singular: str, plural: Optional[str] = None) -> str:
    """A number with its noun in the right form: "1 irrigation", "3 irrigations", "2 activities"."""
    return f"{n} {singular if n == 1 else (plural or singular + 's')}"


def plain(text) -> str:
    """Text from the records, made safe for table cells that use **bold**."""
    if text is None:
        return ""
    text = str(text).strip()
    return text.replace("**", "*").replace("__", "_").replace("--", "–")


def hectares_text(area_m2) -> str:
    """An area in m² as hectares, such as "4.32 ha"."""
    try:
        area = float(area_m2)
    except (TypeError, ValueError):
        return DASH
    if area <= 0:
        return DASH
    return f"{area / 10000:,.2f} ha"


# --------------------------------------------------------------------------- the document


def add_report_fonts(pdf: FPDF) -> None:
    """Adds the reports' fonts (Lato) to a PDF."""
    for style, name in (("", "Regular"), ("B", "Bold"), ("I", "Italic"), ("BI", "BoldItalic")):
        pdf.add_font(SANS, style, os.path.join(FONT_DIR, f"Lato-{name}.ttf"))
    pdf.add_font(SEMIBOLD, "", os.path.join(FONT_DIR, "Lato-Semibold.ttf"))


class ReportPDF(FPDF):
    """An A4 report page with the OpenAgri header, the EU funding footer and page numbers."""

    def __init__(self, kind: str = "Report", report_id: Optional[str] = None, created: Optional[dt.date] = None):
        super().__init__("P", "mm", "A4")
        self.kind = kind
        self.report_id = report_id
        self.created = created or dt.date.today()
        self.running_title = kind
        self.set_margins(LEFT, 16, RIGHT)
        self.set_auto_page_break(True, BOTTOM_MARGIN)
        self.alias_nb_pages()
        add_report_fonts(self)
        self.set_creator("OpenAgri Reporting service")
        self.set_lang("en-GB")
        self.set_title(kind)

    # page furniture --------------------------------------------------------
    def header(self):
        """The logo with the report's kind, date and id on the first page.

        The other pages get a smaller logo and the running title.
        """
        logo = os.path.join(settings.PROJECT_ROOT, "assets", "logo.png")
        if self.page_no() == 1:
            self.image(logo, x=LEFT, y=12, w=36)
            self.text_at(110, 13, self.kind.upper(), 8.5, family=SEMIBOLD, color=PRIMARY, w=84, align="R",
                         spacing=1.1)
            self.text_at(110, 18.5, f"Created {day_long(self.created)}", 8.5, color=MUTED, w=84, align="R")
            if self.report_id:
                self.text_at(110, 22.6, f"Report {self.report_id[:8]}", 7.4, color=MUTED, w=84, align="R")
            self.set_y(31)
            return
        self.image(logo, x=LEFT, y=9, w=22)
        self.text_at(60, 10.5, self.running_title, 8, color=MUTED, w=210 - RIGHT - 60, align="R")
        self.set_draw_color(*DIVIDER)
        self.set_line_width(0.25)
        self.line(LEFT, 19, 210 - RIGHT, 19)
        self.set_y(25)

    def footer(self):
        """The EU funding note, the page number and the date the report was made."""
        y = self.h - 17
        self.set_draw_color(*DIVIDER)
        self.set_line_width(0.25)
        self.line(LEFT, y, 210 - RIGHT, y)
        self.image(os.path.join(settings.PROJECT_ROOT, "assets", "eu.png"), x=LEFT, y=y + 2.2, w=15)
        self.set_xy(LEFT + 17, y + 2.4)
        self.set_font(SANS, "", 6.3)
        self.set_text_color(*MUTED)
        self.multi_cell(118, 2.7, FUNDING_TEXT, align="L")
        self.set_xy(150, y + 2.4)
        self.set_font(SEMIBOLD, "", 8)
        self.set_text_color(*TEXT)
        self.cell(44, 4, f"Page {self.page_no()} of {{nb}}", align="R", new_x=XPos.LEFT, new_y=YPos.NEXT)
        self.set_x(150)
        self.set_font(SANS, "", 6.8)
        self.set_text_color(*MUTED)
        self.cell(44, 3.4, f"Created with OpenAgri on {day(self.created)}", align="R")

    # small helpers ---------------------------------------------------------
    def text_at(self, x, y, text, size, style="", color=TEXT, w=0, align="L", family=SANS, spacing=0.0):
        """Writes text at a position, in the reports' fonts and colours."""
        self.set_xy(x, y)
        self.set_font(family, style, size)
        self.set_text_color(*color)
        if spacing:
            self.set_char_spacing(spacing)
        self.cell(w, size * 0.42, text, align=align)
        if spacing:
            self.set_char_spacing(0)

    def fit_size(self, text, width, size, style="B", family=SANS, smallest=8.0) -> float:
        """The largest font size up to `size` at which `text` fits in `width`."""
        while size > smallest:
            self.set_font(family, style, size)
            if self.get_string_width(text) <= width:
                break
            size -= 0.5
        return size

    def space_left(self) -> float:
        """How much room is left on the page, in mm."""
        return self.h - BOTTOM_MARGIN - self.get_y()

    def keep_space(self, needed: float) -> None:
        """Starts a new page unless `needed` mm are left, so a heading isn't left alone at the bottom."""
        if self.space_left() < needed:
            self.add_page()

    def dot(self, cx, cy, r, color):
        """Draws a filled circle."""
        self.set_fill_color(*color)
        self.ellipse(cx - r, cy - r, 2 * r, 2 * r, style="F")

    def diamond(self, cx, cy, r, color):
        """Draws a filled diamond."""
        self.set_fill_color(*color)
        self.polygon([(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)], style="F")

    # building blocks -------------------------------------------------------
    def title_block(self, title: str, subtitle: str = "", lines: Sequence[str] = ()) -> None:
        """The report's own title under the masthead: e.g. the parcel, then farm and place, then the period."""
        title = title or self.kind
        self.running_title = f"{self.kind}  ·  {title}" + (f"  ·  {subtitle.split('  ')[0]}" if subtitle else "")
        self.set_title(f"{self.kind} - {title}")
        y = max(self.get_y(), 31)
        size = self.fit_size(title, CONTENT_WIDTH, 23, smallest=14)
        self.text_at(LEFT, y + 2, title, size, "B")
        y += 2 + size * 0.5
        if subtitle:
            self.text_at(LEFT, y + 2, subtitle, 10.5, color=MUTED, w=CONTENT_WIDTH)
            y += 6.5
        for line in lines:
            if line:
                self.set_xy(LEFT, y + 1)
                self.set_font(SANS, "", 9)
                self.set_text_color(*TEXT)
                self.multi_cell(CONTENT_WIDTH, 4.2, line, align="L")
                y = self.get_y()
        self.set_fill_color(*ACCENT)
        self.rect(LEFT, y + 3, 22, 1.4, style="F")
        self.set_y(y + 9)

    def key_figures(self, tiles: Sequence[tuple]) -> None:
        """Up to four boxes: (LABEL, value, small line under it)."""
        tiles = [t for t in tiles if t][:4]
        if not tiles:
            return
        self.keep_space(26)
        gap = 3
        w = (CONTENT_WIDTH - gap * (len(tiles) - 1)) / len(tiles)
        h = 21
        x, y = LEFT, self.get_y()
        for label, value, sub in tiles:
            self.set_fill_color(*SUBTLE)
            self.rect(x, y, w, h, style="F", round_corners=True, corner_radius=2)
            self.text_at(x + 3.5, y + 3.2, label.upper(), 6.8, family=SEMIBOLD, color=MUTED, spacing=0.6)
            value = value or DASH
            size = self.fit_size(value, w - 7, 14, smallest=9)
            self.text_at(x + 3.5, y + 8.2 + (14 - size) * 0.18, value, size, "B")
            if sub:
                self.set_font(SANS, "", 7.4)
                if self.get_string_width(sub) > w - 6:
                    while sub and self.get_string_width(sub + "…") > w - 6:
                        sub = sub[:-1]
                    sub = sub.rstrip() + "…"
                self.text_at(x + 3.5, y + 15.4, sub, 7.4, color=MUTED, w=w - 6)
            x += w + gap
        self.set_y(y + h + 7)

    def heading(self, text: str, needs: float = 20) -> None:
        """A section heading, on a new page unless `needs` mm are left under it."""
        self.keep_space(needs)
        y = self.get_y()
        self.text_at(LEFT, y, text, 11, "B")
        self.set_y(y + 7.5)

    def table_height(self, rows: Sequence[Sequence[str]], widths: Sequence[float], font_size: float = 8.8) -> float:
        """Roughly how tall data_table() will draw these rows, to keep short tables on one page."""
        self.set_font(SANS, "", font_size)
        scale = CONTENT_WIDTH / sum(widths)
        total = 8.0
        for values in rows:
            lines = 1
            for value, width in zip(values, widths):
                usable = max(width * scale - 4.4, 5)
                count = 0
                for part in str(value or "").replace("**", "").split("\n"):
                    count += max(1, math.ceil(self.get_string_width(part) * 1.08 / usable))
                lines = max(lines, count)
            total += lines * font_size * 0.48 + 3
        return total

    def needs_for(self, rows: Sequence[Sequence[str]], widths: Sequence[float]) -> float:
        """Space to keep under a section title: the whole table when it fits on a page, else its first rows."""
        if not rows:
            return 26
        height = self.table_height(rows, widths) + 12
        return height if height < 200 else 60

    def section(self, title: str, kind: str = "season", count_text: str = "", needs: float = 32) -> None:
        """A section title with its colour mark and, on the right, how many records it lists."""
        self.keep_space(needs)
        y = self.get_y() + 1.5
        self.set_fill_color(*KIND_COLOURS.get(kind, DARK))
        self.rect(LEFT, y + 0.9, 1.6, 5, style="F", round_corners=True, corner_radius=0.6)
        self.text_at(LEFT + 4, y, title, 13, "B")
        if count_text:
            self.text_at(120, y + 1.2, count_text, 8.5, color=MUTED, w=210 - RIGHT - 120, align="R")
        self.set_y(y + 8.5)

    def data_table(self, headings: Sequence[str], rows: Sequence[Sequence[str]], widths: Sequence[float],
                   aligns: Sequence[str], font_size: float = 8.8) -> None:
        """A light table: tinted heading row, a hairline between rows, every other row shaded.

        Cells may use **bold** for the main value; record texts must go through plain() first.
        """
        if not rows:
            return
        self.set_font(SANS, "", font_size)
        self.set_text_color(*TEXT)
        self.set_draw_color(*DIVIDER)
        self.set_line_width(0.2)
        self.set_fill_color(*TINT)
        with self.table(
            width=CONTENT_WIDTH, col_widths=tuple(widths), text_align=tuple(aligns), v_align="TOP", markdown=True,
            borders_layout=TableBordersLayout.HORIZONTAL_LINES, cell_fill_color=TINT,
            cell_fill_mode=TableCellFillMode.EVEN_ROWS, line_height=font_size * 0.48, padding=(1.5, 2.2, 1.5, 2.2),
            headings_style=FontFace(family=SEMIBOLD, emphasis=None, size_pt=7.8, color=DARK, fill_color=LIGHT),
        ) as table:
            head = table.row()
            for text in headings:
                head.cell(text)
            for values in rows:
                row = table.row()
                for value in values:
                    row.cell(value if value not in (None, "") else DASH)
        self.ln(1.5)

    def note(self, text: str) -> None:
        """A short note under a table, in small grey italics."""
        self.set_x(LEFT)
        self.set_font(SANS, "I", 7.6)
        self.set_text_color(*MUTED)
        self.multi_cell(CONTENT_WIDTH, 3.6, text, align="L")
        self.ln(2)

    def paragraph(self, text: str, size: float = 9, color=TEXT) -> None:
        """A paragraph of text over the full width."""
        self.set_x(LEFT)
        self.set_font(SANS, "", size)
        self.set_text_color(*color)
        self.multi_cell(CONTENT_WIDTH, size * 0.45, text, align="L")
        self.ln(1.5)

    def nothing(self, text: str) -> None:
        """A grey box saying there is nothing to list."""
        self.keep_space(14)
        y = self.get_y()
        self.set_fill_color(*SUBTLE)
        self.rect(LEFT, y, CONTENT_WIDTH, 9, style="F", round_corners=True, corner_radius=1.5)
        self.text_at(LEFT + 4, y + 2.7, text, 8.8, color=MUTED, w=CONTENT_WIDTH - 8)
        self.set_y(y + 12)

    def facts(self, items: Sequence[tuple], x: float = LEFT, y: Optional[float] = None, w: float = 86) -> float:
        """Label above value, one per line; items without a value are left out. Returns the bottom y."""
        y = self.get_y() if y is None else y
        for label, value in items:
            if value in (None, "", DASH):
                continue
            self.text_at(x, y, label, 7.4, family=SEMIBOLD, color=MUTED)
            self.set_xy(x, y + 3.6)
            self.set_font(SANS, "", 9.2)
            self.set_text_color(*TEXT)
            self.multi_cell(w, 4.3, str(value), align="L")
            y = self.get_y() + 2.4
        return y

    def timeline(self, lanes: Sequence[dict], title: str = "Season at a glance") -> None:
        """One row per kind of record on a month scale.

        A lane is {"label", "kind", "events": [{"when": datetime, "marker": "dot"|"diamond", "label": str|None, "kind":
        str|None}], "band": (start, end) or None}.
        """
        moments = [e["when"] for lane in lanes for e in lane.get("events", []) if e.get("when")]
        moments += [m for lane in lanes for m in (lane.get("band") or ()) if m]
        if not moments:
            return
        lane_h, label_w = 6.6, 33
        needed = 9 + lane_h * len(lanes) + 8
        self.keep_space(needed + 4)
        self.heading(title, needs=needed)
        top = self.get_y() + 1
        x0, x1 = LEFT + label_w, 210 - RIGHT - 2
        tz = moments[0].tzinfo
        lo = dt.datetime(min(moments).year, min(moments).month, 1, tzinfo=tz)
        last = max(moments)
        hi = dt.datetime(last.year + (last.month == 12), last.month % 12 + 1, 1, tzinfo=tz)
        months = []
        m = lo
        while m <= hi:
            months.append(m)
            m = dt.datetime(m.year + (m.month == 12), m.month % 12 + 1, 1, tzinfo=tz)
        span_s = (hi - lo).total_seconds() or 1

        def X(moment):
            return x0 + (x1 - x0) * (moment - lo).total_seconds() / span_s

        bottom = top + lane_h * len(lanes)
        self.set_line_width(0.2)
        step = max(1, math.ceil(len(months) / 13))
        for i, m in enumerate(months):
            self.set_draw_color(*DIVIDER)
            self.line(X(m), top - 1, X(m), bottom)
            if i < len(months) - 1 and i % step == 0:
                label = MONTHS[m.month - 1] + (f" {m.year}" if m.month == 1 or i == 0 else "")
                width = X(months[min(i + step, len(months) - 1)]) - X(m)
                self.text_at(X(m), bottom + 1.2, label, 6.8, color=MUTED, w=width, align="C")
        for i, lane in enumerate(lanes):
            cy = top + lane_h * i + lane_h / 2
            self.text_at(LEFT, cy - 1.6, lane["label"], 8, color=TEXT, w=label_w - 2)
            if i:
                self.set_draw_color(*SUBTLE)
                self.line(x0, top + lane_h * i, x1, top + lane_h * i)
            band = lane.get("band")
            if band and band[0] and band[1]:
                self.set_fill_color(*LIGHT)
                self.rect(X(band[0]), cy - 1.6, max(X(band[1]) - X(band[0]), 1), 3.2, style="F",
                          round_corners=True, corner_radius=1.2)
            events = lane.get("events", [])
            if not events and not band:
                self.text_at(x0 + 2, cy - 1.5, "none recorded", 7, "I", MUTED)
            for e in events:
                colour = KIND_COLOURS.get(e.get("kind") or lane["kind"], DARK)
                if e.get("marker") == "diamond":
                    self.diamond(X(e["when"]), cy, 2.0, colour)
                else:
                    self.dot(X(e["when"]), cy, 1.45, colour)
                if e.get("label"):
                    self.set_font(SANS, "B", 7)
                    width = self.get_string_width(e["label"]) + 1
                    if X(e["when"]) + 2.6 + width < x1:
                        self.text_at(X(e["when"]) + 2.6, cy - 1.5, e["label"], 7, "B", colour)
                    else:
                        self.text_at(X(e["when"]) - 2.6 - width, cy - 1.5, e["label"], 7, "B", colour, w=width,
                                     align="R")
        self.set_y(bottom + 8)
