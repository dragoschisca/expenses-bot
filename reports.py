"""Construiește și trimite rapoartele (folosite de comenzi și de scheduler)."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass
from html import escape
from zoneinfo import ZoneInfo

from telegram import Bot
from telegram.constants import ParseMode

import charts
from charts import format_amount
from db import CategoryTotal, Database, PeriodSummary, day_range, month_range, week_range
from models import CATEGORY_EMOJI, CATEGORY_LABELS, Category

MONTHS = (
    "Ianuarie", "Februarie", "Martie", "Aprilie", "Mai", "Iunie", "Iulie",
    "August", "Septembrie", "Octombrie", "Noiembrie", "Decembrie",
)  # fmt: skip


@dataclass(frozen=True)
class Report:
    text: str
    chart: bytes | None


# --- Formatare -------------------------------------------------------------


def today(tz: ZoneInfo) -> dt.date:
    return dt.datetime.now(tz).date()


def format_date(day: dt.date) -> str:
    return f"{day:%d.%m.%Y}"


def safe(text: str, limit: int) -> str:
    """Scurtează întâi, apoi escapează, ca să nu taie o entitate HTML la mijloc."""
    text = " ".join(text.split())
    return escape(text if len(text) <= limit else text[: limit - 1].rstrip() + "…")


def category_name(category: Category) -> str:
    return f"{CATEGORY_EMOJI[category]} {escape(CATEGORY_LABELS[category])}"


def _count(n: int) -> str:
    if n == 1:
        return "1 cheltuială"
    needs_de = n % 100 == 0 or n % 100 >= 20
    return f"{n} {'de ' if needs_de else ''}cheltuieli"


def _category_lines(categories: Iterable[CategoryTotal], total: float) -> list[str]:
    return [
        f"{category_name(c.category)}: {format_amount(c.total)} ({c.total / total:.0%})"
        for c in categories
    ]


def _header(title: str, summary: PeriodSummary) -> list[str]:
    return [
        f"<b>{title}</b>",
        f"Total: <b>{format_amount(summary.total)} {summary.currency}</b>"
        f" · {_count(summary.count)}",
    ]


def _month_title(day: dt.date) -> str:
    return f"{MONTHS[day.month - 1]} {day.year}"


# --- Rapoarte (sincrone; se apelează prin asyncio.to_thread) ----------------


def build_daily(db: Database, user_id: int, day: dt.date) -> list[Report]:
    title = f"Cheltuieli {format_date(day)}"
    return [
        Report(
            "\n".join(
                [*_header(f"📅 {title}", s), "", *_category_lines(s.by_category, s.total)]
            ),
            charts.donut_chart(s, title),
        )
        for s in db.summarize(user_id, *day_range(day))
    ]


def _comparison(total: float, previous: float) -> str:
    if not previous:
        return "Săptămâna trecută: nicio cheltuială"
    diff = round(total - previous, 2)
    if diff == 0:
        change = "la fel"
    else:
        arrow, sign = ("📈", "+") if diff > 0 else ("📉", "−")
        change = f"{arrow} {sign}{format_amount(abs(diff))} ({sign}{abs(diff) / previous:.0%})"
    return f"Săptămâna trecută: {format_amount(previous)} · {change}"


def build_weekly(db: Database, user_id: int, day: dt.date) -> list[Report]:
    start, end = week_range(day)
    title = f"Săptămâna {start:%d.%m} – {format_date(end)}"
    current = db.summarize(user_id, start, end)
    previous = {
        s.currency: s.total
        for s in db.summarize(user_id, *week_range(start - dt.timedelta(days=1)))
    }
    reports = [
        Report(
            "\n".join(
                [
                    *_header(f"🗓️ {title}", s),
                    _comparison(s.total, previous.pop(s.currency, 0)),
                    "",
                    *_category_lines(s.by_category, s.total),
                ]
            ),
            charts.weekly_chart(s, title),
        )
        for s in current
    ]
    # Valute folosite doar săptămâna trecută: fără grafic, dar scăderea contează.
    reports += [
        Report(
            f"<b>🗓️ {title}</b>\nTotal: <b>{format_amount(0)} {currency}</b>\n"
            + _comparison(0, total),
            None,
        )
        for currency, total in previous.items()
    ]
    return reports


def build_monthly(db: Database, user_id: int, day: dt.date) -> list[Report]:
    title = _month_title(day)
    reports = []
    for s in db.summarize(user_id, *month_range(day)):
        lines = [*_header(f"📊 {title}", s), "", *_category_lines(s.by_category, s.total)]
        if s.top_merchants:
            lines += ["", "<b>Top magazine/servicii</b>"]
            lines += [
                f"{i}. {safe(m.merchant, 40)}: {format_amount(m.total)}"
                for i, m in enumerate(s.top_merchants, 1)
            ]
        reports.append(Report("\n".join(lines), charts.donut_chart(s, title)))
    return reports


def categories_text(db: Database, user_id: int, day: dt.date) -> str | None:
    """Rezumatul pe categorii al lunii, câte o secțiune per valută."""
    sections = [
        "\n".join(
            [
                f"<b>{format_amount(s.total)} {s.currency}</b> · {_count(s.count)}",
                *_category_lines(s.by_category, s.total),
            ]
        )
        for s in db.summarize(user_id, *month_range(day))
    ]
    if not sections:
        return None
    return "\n\n".join([f"<b>🗂️ Categorii · {_month_title(day)}</b>", *sections])


async def send_reports(bot: Bot, chat_id: int, reports: Iterable[Report]) -> None:
    for report in reports:
        if report.chart is None:
            await bot.send_message(chat_id, report.text, parse_mode=ParseMode.HTML)
        else:
            await bot.send_photo(
                chat_id, report.chart, caption=report.text, parse_mode=ParseMode.HTML
            )
