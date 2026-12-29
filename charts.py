"""Grafice PNG (temă întunecată) pentru rapoarte. Funcții pure: sumar -> bytes."""

from __future__ import annotations

import io
import math
import textwrap
import threading
from typing import TYPE_CHECKING

import matplotlib

matplotlib.use("Agg")

from matplotlib.backends.backend_agg import FigureCanvasAgg  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.patches import Circle, PathPatch, Wedge  # noqa: E402
from matplotlib.path import Path  # noqa: E402

from models import CATEGORY_LABELS, Category  # noqa: E402

if TYPE_CHECKING:
    from matplotlib.axes import Axes
    from matplotlib.text import Text

    from db import PeriodSummary

SURFACE = "#191919"
INK = "#efefef"
MUTED = "#9c9c9c"
TRACK = "#2c2c2c"
# Neutru, ca barele zilelor să nu fie confundate cu o categorie.
DAY_BAR = "#c4c8d0"

# Culoarea ține de categorie, nu de locul ei în clasament.
CATEGORY_COLORS: dict[Category, str] = {
    Category.FOOD_GROCERIES: "#338ced",
    Category.DINING_DELIVERY: "#e76624",
    Category.TRANSPORT: "#00a888",
    Category.HEALTH_FITNESS: "#d28e05",
    Category.ENTERTAINMENT: "#e24d8b",
    Category.SHOPPING: "#0aac23",
    Category.BILLS_SUBSCRIPTIONS: "#9887ef",
    Category.EDUCATION: "#eb6263",
    Category.OTHER: "#8a8a8a",
}

DAY_LABELS = ("Lun", "Mar", "Mie", "Joi", "Vin", "Sâm", "Dum")

WIDTH = 1080
MARGIN = 56
CONTENT = WIDTH - 2 * MARGIN
DPI = 100

# Matplotlib nu garantează thread-safety (cache-uri de fonturi), iar apelanții
# folosesc asyncio.to_thread.
_render_lock = threading.Lock()


def format_amount(value: float) -> str:
    """1234.5 -> '1 234,50' (spații care nu se rup)."""
    return f"{value:,.2f}".replace(",", "\u00a0").replace(".", ",")


def _format_short(value: float) -> str:
    """Etichetă scurtă pentru coloanele zilelor."""
    for limit, unit in ((1e9, "mld"), (1e6, "mln")):
        if value >= limit:
            return f"{format_amount(value / limit)}\u00a0{unit}"
    if value >= 1000:
        return format_amount(math.floor(value + 0.5)).removesuffix(",00")
    return format_amount(value) if value else "0"


def _format_percent(value: float, total: float) -> str:
    percent = 100 * value / total if total else 0.0
    if 0 < percent < 0.1:
        return "<0,1%"
    return f"{percent:.1f}%".replace(".", ",")


def _canvas(height: float) -> tuple[Figure, Axes]:
    """O singură axă în pixeli, cu originea stânga-sus."""
    fig = Figure(figsize=(WIDTH / DPI, height / DPI), dpi=DPI, facecolor=SURFACE)
    FigureCanvasAgg(fig)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_xlim(0, WIDTH)
    ax.set_ylim(height, 0)
    ax.axis("off")
    return fig, ax


def _text(ax: Axes, x: float, y: float, value: str, px: float, **kwargs) -> Text:
    # parse_math=False: `$` rămâne text simplu.
    options = {"color": INK, "va": "center", "parse_math": False} | kwargs
    return ax.text(x, y, value, fontsize=px * 72 / DPI, **options)


def _width(text: Text) -> float:
    return text.get_window_extent().width


def _fit(text: Text, max_width: float) -> None:
    width = _width(text)
    if width > max_width:
        text.set_fontsize(text.get_fontsize() * max_width / width)


def _title(ax: Axes, title: str) -> None:
    lines = textwrap.wrap(title, 34, max_lines=2, placeholder="…") or [""]
    text = _text(ax, WIDTH / 2, 88, "\n".join(lines), 48, ha="center", weight="bold")
    _fit(text, CONTENT)


def _bar(ax: Axes, points: list[tuple[float, float]], color: str) -> None:
    """Bară cu capătul dinspre valoare rotunjit; `points`: bază, colț, colț, bază."""
    base1, corner1, corner2, base2 = points
    radius = min(8.0, math.dist(base1, corner1), math.dist(corner1, corner2) / 2)

    def toward(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
        ratio = radius / (math.dist(a, b) or 1)
        return a[0] + (b[0] - a[0]) * ratio, a[1] + (b[1] - a[1]) * ratio

    vertices = [
        base1,
        toward(corner1, base1),
        corner1,
        toward(corner1, corner2),
        toward(corner2, corner1),
        corner2,
        toward(corner2, base2),
        base2,
        base1,
    ]
    codes = [
        Path.MOVETO,
        Path.LINETO,
        Path.CURVE3,
        Path.CURVE3,
        Path.LINETO,
        Path.CURVE3,
        Path.CURVE3,
        Path.LINETO,
        Path.CLOSEPOLY,
    ]
    ax.add_patch(PathPatch(Path(vertices, codes), facecolor=color, linewidth=0))


def _category_rows(
    ax: Axes, summary: PeriodSummary, top: float, step: float, *, bars: bool
) -> None:
    """Rânduri «culoare, nume, sumă, procent»; opțional cu bară orizontală dedesubt."""
    percent_left = WIDTH - MARGIN - 146
    names: list[Text] = []
    amounts: list[Text] = []
    largest = max((item.total for item in summary.by_category), default=0.0)

    for index, item in enumerate(summary.by_category):
        y = top + index * step
        color = CATEGORY_COLORS[item.category]
        ax.add_patch(Circle((MARGIN + 14, y), 14, facecolor=color, linewidth=0))
        names.append(_text(ax, MARGIN + 46, y, CATEGORY_LABELS[item.category], 35))
        amounts.append(
            _text(ax, percent_left, y, format_amount(item.total), 35, ha="right")
        )
        percent = _format_percent(item.total, summary.total)
        _text(ax, WIDTH - MARGIN, y, percent, 32, ha="right", color=MUTED)
        if bars:
            y1, y2 = y + 30, y + 48
            _bar(
                ax,
                [(MARGIN, y1), (WIDTH - MARGIN, y1), (WIDTH - MARGIN, y2), (MARGIN, y2)],
                TRACK,
            )
            end = MARGIN + max(3.0, CONTENT * item.total / largest)
            _bar(ax, [(MARGIN, y1), (end, y1), (end, y2), (MARGIN, y2)], color)

    if names:
        # Aceeași mărime pe toate rândurile, chiar și când sumele sunt uriașe.
        needed = max(map(_width, names)) + max(map(_width, amounts))
        available = percent_left - MARGIN - 46 - 24
        if needed > available:
            for text in names + amounts:
                text.set_fontsize(text.get_fontsize() * available / needed)


def _png(fig: Figure) -> bytes:
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", dpi=DPI, facecolor=SURFACE)
    return buffer.getvalue()


def donut_chart(summary: PeriodSummary, title: str) -> bytes:
    """Distribuția pe categorii, cu totalul în centru și legendă dedesubt."""
    with _render_lock:
        legend_top, step = 900, 72
        rows = len(summary.by_category)
        fig, ax = _canvas(legend_top + max(rows - 1, 0) * step + 80)
        _title(ax, title)

        center, radius, thickness = (WIDTH / 2, 500), 320, 92
        ax.add_patch(
            Wedge(center, radius, 0, 360, width=thickness, facecolor=TRACK, linewidth=0)
        )
        whole = sum(item.total for item in summary.by_category)
        angle = -90.0  # ora 12; axa y e inversată, deci crește în sens orar
        for item in summary.by_category if whole else ():
            sweep = 360 * item.total / whole
            ax.add_patch(
                Wedge(
                    center,
                    radius,
                    angle,
                    angle + sweep,
                    width=thickness,
                    facecolor=CATEGORY_COLORS[item.category],
                    edgecolor=SURFACE,
                    linewidth=2 if rows > 1 else 0,
                )
            )
            angle += sweep

        x, y = center
        total = _text(
            ax, x, y - 18, format_amount(summary.total), 76, ha="center", weight="bold"
        )
        _fit(total, 2 * (radius - thickness) - 60)
        _text(ax, x, y + 52, str(summary.currency), 40, ha="center", color=MUTED)

        _category_rows(ax, summary, legend_top, step, bars=False)
        return _png(fig)


def weekly_chart(summary: PeriodSummary, title: str) -> bytes:
    """Coloane Luni-Duminică, apoi distribuția pe categorii ca bare orizontale."""
    with _render_lock:
        rows_top, step = 850, 100
        rows = len(summary.by_category)
        fig, ax = _canvas(rows_top + max(rows - 1, 0) * step + 100)
        _title(ax, title)
        total = f"Total: {format_amount(summary.total)} {summary.currency}"
        _fit(_text(ax, WIDTH / 2, 186, total, 42, ha="center"), CONTENT)

        days = [0.0] * 7
        for day, amount in summary.by_day.items():
            days[day.weekday()] += amount
        baseline, plot_height = 660, 350
        largest = max(days)
        slot = CONTENT / 7
        labels: list[Text] = []
        for index, amount in enumerate(days):
            x = MARGIN + slot * (index + 0.5)
            height = 0.0
            if amount > 0:
                height = max(3.0, plot_height * amount / largest)
                left, right, top = x - 42, x + 42, baseline - height
                _bar(
                    ax,
                    [(left, baseline), (left, top), (right, top), (right, baseline)],
                    DAY_BAR,
                )
            labels.append(
                _text(
                    ax,
                    x,
                    baseline - height - 26,
                    _format_short(amount),
                    30,
                    ha="center",
                    color=INK if amount else MUTED,
                )
            )
            _text(ax, x, baseline + 34, DAY_LABELS[index], 34, ha="center", color=MUTED)
        widest = max(map(_width, labels))
        if widest > slot - 10:
            for label in labels:
                label.set_fontsize(label.get_fontsize() * (slot - 10) / widest)
        ax.plot([MARGIN, WIDTH - MARGIN], [baseline] * 2, color="#4a4a4a", linewidth=1.5)

        _text(ax, MARGIN, rows_top - 74, "Pe categorii", 38, weight="bold")
        if not rows:
            _text(ax, MARGIN, rows_top, "Fără cheltuieli", 35, color=MUTED)
        _category_rows(ax, summary, rows_top, step, bars=True)
        return _png(fig)
