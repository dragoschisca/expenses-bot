from __future__ import annotations

import datetime as dt
import struct
import warnings
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

import charts
from models import CATEGORY_LABELS, Category, Currency

MONDAY = dt.date(2026, 12, 21)
ALL_NINE = [2450.5, 1320, 845.25, 600, 410, 385.9, 240, 120, 12.3]


def make_summary(totals, days=None, currency=Currency.MDL):
    """Echivalent duck-typed pentru db.PeriodSummary."""
    total = sum(totals)
    days = days if days is not None else [total, 0, 0, 0, 0, 0, 0]
    return SimpleNamespace(
        currency=currency,
        start=MONDAY,
        end=MONDAY + dt.timedelta(days=6),
        total=total,
        count=len(totals),
        by_category=[
            SimpleNamespace(category=c, total=t, count=1)
            for c, t in zip(Category, totals)
        ],
        by_day={MONDAY + dt.timedelta(days=i): v for i, v in enumerate(days)},
        top_merchants=[],
    )


def png_size(data: bytes) -> tuple[int, int]:
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert data.rstrip().endswith(b"IEND\xaeB`\x82")
    return struct.unpack(">II", data[16:24])


@pytest.fixture(autouse=True)
def fail_on_warnings():
    """Un glif lipsă din font (emoji, diacritice) produce UserWarning."""
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        yield


@pytest.mark.parametrize("render", [charts.donut_chart, charts.weekly_chart])
@pytest.mark.parametrize(
    "totals",
    [
        [45.0],
        ALL_NINE,
        [0.01],
        [9_999_999_999.99, 0.01],
        [9_999_999_999.99] * 9,
        [],
    ],
    ids=["one", "nine", "tiny", "huge-and-tiny", "nine-huge", "empty"],
)
def test_renders_phone_friendly_png(render, totals):
    width, height = png_size(render(make_summary(totals), "Săptămâna 21–27 decembrie"))
    assert width == 1080
    assert 0.8 <= height / width <= 1.8


@pytest.mark.parametrize("render", [charts.donut_chart, charts.weekly_chart])
@pytest.mark.parametrize("title", ["", "Cost $5 și $x^{ $", "Un titlu lung " * 12])
def test_titles_are_plain_text(render, title):
    png_size(render(make_summary([10, 5], currency=Currency.USD), title))


def test_weekly_accepts_all_days_filled():
    png_size(charts.weekly_chart(make_summary([700], [100] * 7), "Săptămâna"))


def test_every_category_has_distinct_color_and_label():
    assert set(charts.CATEGORY_COLORS) == set(Category) == set(CATEGORY_LABELS)
    assert len(set(charts.CATEGORY_COLORS.values())) == len(Category)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(0, "0,00"), (45, "45,00"), (1234.5, "1 234,50"), (1234567.891, "1 234 567,89")],
)
def test_format_amount(value, expected):
    assert charts.format_amount(value) == expected.replace(" ", "\u00a0")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, "0"),
        (45.5, "45,50"),
        (1234.5, "1 235"),
        (2_500_000, "2,50 mln"),
        (3e9, "3,00 mld"),
    ],
)
def test_format_short(value, expected):
    assert charts._format_short(value) == expected.replace(" ", "\u00a0")


def test_format_percent():
    assert charts._format_percent(1, 3) == "33,3%"
    assert charts._format_percent(5, 5) == "100,0%"
    assert charts._format_percent(0.01, 1e6) == "<0,1%"
    assert charts._format_percent(0, 0) == "0,0%"


def test_concurrent_rendering_matches_sequential():
    jobs = [
        (render, make_summary(totals), f"Raport {i}")
        for i, totals in enumerate([[10], ALL_NINE, [3, 2, 1]])
        for render in (charts.donut_chart, charts.weekly_chart)
    ]
    expected = [render(summary, title) for render, summary, title in jobs]
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(r, s, t) for r, s, t in jobs * 2]
        assert [f.result() for f in futures] == expected * 2
