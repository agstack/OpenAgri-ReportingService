"""The charts in the reports: bars per irrigation and lines over time, in the reports' colours."""

import io
import os
from typing import Sequence

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402

from utils.report_style import FONT_DIR, MONTHS, KIND_COLOURS, TEXT, MUTED, DIVIDER  # noqa: E402

for _name in ("Lato-Regular.ttf", "Lato-Bold.ttf"):
    font_manager.fontManager.addfont(os.path.join(FONT_DIR, _name))


def _rgb(colour):
    return tuple(c / 255 for c in colour)


def bar_chart(points: Sequence[tuple], unit: str, kind: str = "irrigation",
              width_mm: float = 178, height_mm: float = 58) -> io.BytesIO:
    """A quiet bar chart for a report page, as a PNG.

    One bar per (date, value), the value written above each bar, in the report's font and the colour of its kind
    of record.
    """
    with plt.rc_context({"font.family": "Lato", "font.size": 8, "axes.edgecolor": _rgb(DIVIDER),
                         "axes.labelcolor": _rgb(MUTED), "xtick.color": _rgb(MUTED), "ytick.color": _rgb(MUTED)}):
        fig, ax = plt.subplots(figsize=(width_mm / 25.4, height_mm / 25.4), dpi=220)
        labels = [f"{d.day} {MONTHS[d.month - 1]}" for d, _ in points]
        values = [v for _, v in points]
        positions = range(len(points))
        bars = ax.bar(positions, values, width=0.58, color=_rgb(KIND_COLOURS.get(kind, (43, 100, 168))))
        top = max(values) if values else 1
        for bar, value in zip(bars, values):
            text = f"{value:.0f}" if value >= 10 else f"{value:.1f}"
            ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + top * 0.03, text, ha="center",
                    va="bottom", fontsize=7.5, fontweight="bold", color=_rgb(TEXT))
        ax.set_xticks(list(positions))
        ax.set_xticklabels(labels, fontsize=7.5)
        if len(points) > 14:
            for i, tick in enumerate(ax.get_xticklabels()):
                tick.set_visible(i % max(1, len(points) // 12) == 0)
        ax.set_ylim(0, top * 1.22 or 1)
        ax.set_ylabel(unit, fontsize=7.5)
        ax.yaxis.grid(True, color=_rgb(DIVIDER), linewidth=0.6)
        ax.set_axisbelow(True)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.tick_params(axis="both", length=0, pad=4)
        fig.tight_layout(pad=0.4)
        image = io.BytesIO()
        fig.savefig(image, format="png", transparent=False, facecolor="white")
        plt.close(fig)
    image.seek(0)
    return image


def line_chart(points: Sequence[tuple], unit: str, kind: str = "compost",
               width_mm: float = 178, height_mm: float = 52) -> io.BytesIO:
    """A quiet line chart of measurements over time, (datetime, value) pairs, each point marked. Returns a PNG."""
    import matplotlib.dates as mdates
    from matplotlib.ticker import FuncFormatter

    colour = _rgb(KIND_COLOURS.get(kind, (43, 100, 168)))
    with plt.rc_context({"font.family": "Lato", "font.size": 8, "axes.edgecolor": _rgb(DIVIDER),
                         "axes.labelcolor": _rgb(MUTED), "xtick.color": _rgb(MUTED), "ytick.color": _rgb(MUTED)}):
        fig, ax = plt.subplots(figsize=(width_mm / 25.4, height_mm / 25.4), dpi=220)
        times = [t.replace(tzinfo=None) for t, _ in points]
        values = [v for _, v in points]
        ax.plot(times, values, color=colour, linewidth=1.6, marker="o", markersize=4,
                markerfacecolor="white", markeredgewidth=1.4)
        spread = max(values) - min(values)
        for t, v in zip(times, values):
            ax.annotate(f"{v:.0f}" if abs(v) >= 10 and spread >= 10 else f"{v:.1f}", (t, v), textcoords="offset points",
                        xytext=(0, 6), ha="center", fontsize=7, fontweight="bold", color=_rgb(TEXT))
        low, high = min(values), max(values)
        pad = (high - low) * 0.25 or max(abs(high) * 0.2, 1)
        ax.set_ylim(low - pad, high + pad * 1.4)
        ax.set_ylabel(unit, fontsize=7.5)
        ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=8))
        ax.xaxis.set_major_formatter(FuncFormatter(
            lambda x, _: f"{mdates.num2date(x).day} {MONTHS[mdates.num2date(x).month - 1]}"))
        ax.yaxis.grid(True, color=_rgb(DIVIDER), linewidth=0.6)
        ax.set_axisbelow(True)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.tick_params(axis="both", length=0, pad=4, labelsize=7.5)
        fig.tight_layout(pad=0.4)
        image = io.BytesIO()
        fig.savefig(image, format="png", facecolor="white")
        plt.close(fig)
    image.seek(0)
    return image
