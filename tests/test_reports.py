import datetime as dt
import re
from html import unescape
from unittest.mock import AsyncMock

import pytest

import reports
from db import Database
from models import Category, Currency, ExpenseData
from reports import Report

USER = 42
DAY = dt.date(2026, 5, 13)  # miercuri
LAST_WEEK = DAY - dt.timedelta(days=7)
PNG = b"\x89PNG"


@pytest.fixture
def db(tmp_path):
    database = Database(f"sqlite:///{tmp_path}/t.db")
    database.init()
    yield database
    database.close()


def add(db, amount, day=DAY, currency="MDL", category=Category.OTHER, merchant=None):
    db.add_expense(
        USER,
        ExpenseData(
            total_amount=amount, currency=Currency(currency), merchant=merchant,
            category=category, description="x", date=day,
        ),
    )  # fmt: skip


def plain(text: str) -> str:
    return unescape(re.sub(r"<[^>]+>", "", text)).replace("\u00a0", " ")


def test_empty_periods(db):
    for build in (reports.build_daily, reports.build_weekly, reports.build_monthly):
        assert build(db, USER, DAY) == []
    assert reports.categories_text(db, USER, DAY) is None


def test_daily_keeps_currencies_separate(db):
    add(db, 1000)
    add(db, 234.5, category=Category.TRANSPORT)
    add(db, 10, currency="EUR")
    add(db, 99, day=DAY - dt.timedelta(days=1))
    mdl, eur = reports.build_daily(db, USER, DAY)
    assert "Total: 1 234,50 MDL · 2 cheltuieli" in plain(mdl.text)
    assert "Transport: 234,50 (19%)" in plain(mdl.text)
    assert "EUR" not in mdl.text
    assert "Total: 10,00 EUR · 1 cheltuială" in plain(eur.text)
    assert mdl.chart.startswith(PNG) and eur.chart.startswith(PNG)


@pytest.mark.parametrize(
    ("current", "previous", "expected"),
    [
        (150, 100, "Săptămâna trecută: 100,00 · 📈 +50,00 (+50%)"),
        (50, 200, "Săptămâna trecută: 200,00 · 📉 −150,00 (−75%)"),
        (100, 100, "Săptămâna trecută: 100,00 · la fel"),
        (100, None, "Săptămâna trecută: nicio cheltuială"),
    ],
)
def test_weekly_comparison(db, current, previous, expected):
    add(db, current)
    if previous:
        add(db, previous, day=LAST_WEEK)
    [report] = reports.build_weekly(db, USER, DAY)
    assert expected in plain(report.text)
    assert "Săptămâna 11.05 – 17.05.2026" in report.text
    assert report.chart.startswith(PNG)


def test_weekly_currency_used_only_last_week(db):
    add(db, 100)
    add(db, 20, day=LAST_WEEK, currency="EUR")
    mdl, eur = reports.build_weekly(db, USER, DAY)
    assert "nicio cheltuială" in mdl.text
    assert eur.chart is None
    assert "Total: 0,00 EUR" in plain(eur.text)
    assert "20,00 · 📉 −20,00 (−100%)" in plain(eur.text)


def test_monthly_has_top_merchants_escaped(db):
    for amount, merchant in [(50, "A&B <b>"), (40, "Linella"), (30, "Bolt"), (20, "Zara")]:
        add(db, amount, merchant=merchant)
    [report] = reports.build_monthly(db, USER, DAY)
    assert "Mai 2026" in report.text
    assert "1. A&amp;B &lt;b&gt;: 50,00" in report.text
    assert "3. Bolt" in report.text
    assert "Zara" not in report.text


def test_worst_case_fits_caption_limit(db):
    for i, category in enumerate(Category):
        add(db, 9_000_000_000 + i, category=category, merchant=f"{i}" + "&" * 254)
        add(db, 9_000_000_000, category=category, day=LAST_WEEK)
    for build in (reports.build_daily, reports.build_weekly, reports.build_monthly):
        [report] = build(db, USER, DAY)
        # Telegram numără unități UTF-16, după interpretarea HTML-ului.
        assert len(plain(report.text).encode("utf-16-le")) // 2 <= 1024


def test_categories_text_per_currency(db):
    add(db, 75, category=Category.DINING_DELIVERY)
    add(db, 25)
    add(db, 5, currency="USD")
    text = reports.categories_text(db, USER, DAY)
    assert "Restaurante &amp; livrări: 75,00 (75%)" in text
    assert "100,00 MDL" in plain(text) and "5,00 USD" in plain(text)


def test_safe_truncates_before_escaping():
    assert reports.safe("&&&&&", 3) == "&amp;&amp;…"


async def test_send_reports_picks_photo_or_message():
    bot = AsyncMock()
    await reports.send_reports(bot, 7, [Report("a", b"png"), Report("b", None)])
    bot.send_photo.assert_awaited_once_with(7, b"png", caption="a", parse_mode="HTML")
    bot.send_message.assert_awaited_once_with(7, "b", parse_mode="HTML")
