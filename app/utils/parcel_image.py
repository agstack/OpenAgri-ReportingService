"""Drawing a parcel's map in a report: its boundary or its point, with a scale bar."""

import io
import logging
import math

from fpdf.enums import PathPaintRule
from fpdf.drawing import DeviceRGB

from utils.osm_static_map import fetch_osm_map_for_bbox, lonlat_to_pixel_in_crop, OSMMapException
from utils.parcel_geometry import parse_wkt_rings, compute_padded_bbox, compute_point_bbox, ParcelGeometryException

logger = logging.getLogger(__name__)

PARCEL_IMAGE_WIDTH_MM = 100
PARCEL_IMAGE_ASPECT_RATIO = 4 / 3
PARCEL_POINT_MARKER_RADIUS_MM = 2.5


def place_centered_parcel_image(pdf, image_bytes: bytes, aspect: float):
    """Place a parcel image centered on the page at a fixed width.

    The height follows from aspect (pixel_width / pixel_height).
    """
    pdf.ln(2)
    w = PARCEL_IMAGE_WIDTH_MM
    h = PARCEL_IMAGE_WIDTH_MM / aspect
    x_start = (pdf.w - w) / 2
    pdf.set_x(x_start)
    info = pdf.image(io.BytesIO(image_bytes), type="png", w=w, h=h)
    return info, x_start


def draw_pin_marker(pdf, tip_x: float, tip_y: float, radius_mm: float = PARCEL_POINT_MARKER_RADIUS_MM) -> None:
    """Draw a classic map pin (teardrop) with its tip, the exact location, at (tip_x, tip_y).

    Its round head is above the tip, built from tangent lines and a circular arc rather than an icon file, so it
    scales cleanly.
    """
    distance_to_tip = 2.4 * radius_mm
    tangent_angle = math.acos(1 / 2.4)
    head_x, head_y = tip_x, tip_y - distance_to_tip
    angle_right = math.radians(90) - tangent_angle
    angle_left = math.radians(90) + tangent_angle
    tangent_right = (
        head_x + radius_mm * math.cos(angle_right),
        head_y + radius_mm * math.sin(angle_right),
    )
    tangent_left = (
        head_x + radius_mm * math.cos(angle_left),
        head_y + radius_mm * math.sin(angle_left),
    )

    with pdf.new_path(paint_rule=PathPaintRule.STROKE_FILL_NONZERO) as path:
        path.style.fill_color = DeviceRGB(0.86, 0.13, 0.13)
        path.style.stroke_color = DeviceRGB(0.55, 0.05, 0.05)
        path.style.stroke_width = 0.25
        path.move_to(tip_x, tip_y)
        path.line_to(*tangent_left)
        path.arc_to(rx=radius_mm, ry=radius_mm, rotation=0, large_arc=True, positive_sweep=True,
                    x=tangent_right[0], y=tangent_right[1])
        path.line_to(tip_x, tip_y)
        path.close()

    with pdf.new_path(paint_rule=PathPaintRule.FILL_NONZERO) as path:
        path.style.fill_color = DeviceRGB(1, 1, 1)
        path.circle(head_x, head_y, radius_mm * 0.38)


def render_parcel_point_image(pdf, lat: float, lon: float) -> bool:
    """Render an OSM map centered on (lat, lon) with a pin marker.

    For when no parcel boundary is available, only a single point location.
    """
    try:
        bbox = compute_point_bbox(lat, lon, target_aspect_ratio=PARCEL_IMAGE_ASPECT_RATIO)
        image_bytes, zoom, origin_x, origin_y, px_w, px_h = fetch_osm_map_for_bbox(*bbox)
    except OSMMapException as e:
        logger.info(f"Point map unavailable: {e}")
        return False

    info, x_start = place_centered_parcel_image(pdf, image_bytes, aspect=px_w / px_h)
    y_start = pdf.get_y() - info.rendered_height

    px, py = lonlat_to_pixel_in_crop(lon, lat, zoom, origin_x, origin_y)
    marker_x = x_start + (px / px_w) * info.rendered_width
    marker_y = y_start + (py / px_h) * info.rendered_height

    try:
        draw_pin_marker(pdf, marker_x, marker_y)
    except Exception:
        logger.exception("Error drawing point marker, map image kept without it")
    return True


# --------------------------------------------------------------------------- map placed in a page layout

SCALE_STEPS_M = (5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000)


def _scale_bar(pdf, x: float, y: float, w_mm: float, metres_wide: float) -> None:
    """A short ruler in the map's lower-left corner, sized to a round distance."""
    from utils.report_style import TEXT, SANS

    if metres_wide <= 0:
        return
    target = metres_wide * 0.25
    step = min(SCALE_STEPS_M, key=lambda s: abs(s - target))
    bar = step / metres_wide * w_mm
    label = f"{step // 1000} km" if step >= 1000 else f"{step} m"
    pdf.set_font(SANS, "", 6.8)
    box_w = bar + pdf.get_string_width(label) + 5
    with pdf.local_context(fill_opacity=0.85):
        pdf.set_fill_color(255, 255, 255)
        pdf.rect(x - 1.5, y - 2.2, box_w, 5.6, style="F", round_corners=True, corner_radius=1)
    pdf.set_draw_color(*TEXT)
    pdf.set_line_width(0.4)
    pdf.line(x, y + 1.5, x + bar, y + 1.5)
    pdf.line(x, y + 0.6, x, y + 1.5)
    pdf.line(x + bar, y + 0.6, x + bar, y + 1.5)
    pdf.set_xy(x + bar + 1.5, y - 0.2)
    pdf.set_text_color(*TEXT)
    pdf.cell(0, 2.9, label)


def draw_parcel_map(pdf, wkt: str | None, lat: float | None, lon: float | None,
                    x: float, y: float, w: float) -> float:
    """The parcel on an OpenStreetMap map at (x, y), w mm wide; returns the height used.

    The boundary is outlined in the dashboard's blue (a pin when only the parcel's point is known), with a scale
    bar and the map credit OpenStreetMap's licence requires. 0 when no map could be made (nothing is drawn then).
    """
    from utils.report_style import DARK, PRIMARY, DIVIDER, MUTED, SANS

    rings = None
    try:
        if wkt:
            rings = parse_wkt_rings(wkt)
            bbox = compute_padded_bbox(rings, target_aspect_ratio=PARCEL_IMAGE_ASPECT_RATIO)
        elif lat and lon:
            bbox = compute_point_bbox(lat, lon, target_aspect_ratio=PARCEL_IMAGE_ASPECT_RATIO)
        else:
            return 0
        image_bytes, zoom, origin_x, origin_y, px_w, px_h = fetch_osm_map_for_bbox(*bbox)
    except (ParcelGeometryException, OSMMapException) as e:
        logger.info(f"Parcel map unavailable: {e}")
        return 0

    h = w * px_h / px_w
    pdf.image(io.BytesIO(image_bytes), type="png", x=x, y=y, w=w, h=h)

    def on_page(lon_, lat_):
        px, py = lonlat_to_pixel_in_crop(lon_, lat_, zoom, origin_x, origin_y)
        return x + px / px_w * w, y + py / px_h * h

    try:
        if rings:
            for ring in rings:
                points = [on_page(p[0], p[1]) for p in ring]
                pdf.set_fill_color(*PRIMARY)
                with pdf.local_context(fill_opacity=0.18):
                    pdf.polygon(points, style="F")
                pdf.set_draw_color(*DARK)
                pdf.set_line_width(0.6)
                pdf.polygon(points, style="D")
        else:
            draw_pin_marker(pdf, *on_page(lon, lat))
    except Exception:
        logger.exception("Error drawing the parcel on its map, map kept without it")

    min_lon, min_lat, max_lon, max_lat = bbox
    metres_wide = (max_lon - min_lon) * 111320 * math.cos(math.radians((min_lat + max_lat) / 2))
    _scale_bar(pdf, x + 3, y + h - 5.5, w, metres_wide)

    pdf.set_draw_color(*DIVIDER)
    pdf.set_line_width(0.3)
    pdf.rect(x, y, w, h)
    pdf.set_xy(x, y + h + 1.2)
    pdf.set_font(SANS, "", 6.8)
    pdf.set_text_color(*MUTED)
    caption = "Parcel boundary as recorded." if rings else "Parcel location as recorded (no boundary)."
    pdf.cell(w, 3, f"{caption} Map data © OpenStreetMap contributors.")
    return h + 5
