"""Rapoartele automate, prin JobQueue (APScheduler)."""

from __future__ import annotations

import asyncio
import datetime as dt
from collections.abc import Callable

from telegram.ext import Application, ContextTypes

import reports
from config import Settings
from db import Database

SUNDAY = 0  # în run_daily (PTB >= 20): 0 = duminică ... 6 = sâmbătă
LAST_DAY = -1

# Un raport întârziat (laptop în sleep, rețea lentă) se trimite totuși, dar numai cât
# timp e încă aceeași zi: 22:00 + 110 min = 23:50.
JOB_KWARGS = {"misfire_grace_time": 110 * 60, "coalesce": True}

Builder = Callable[[Database, int, dt.date], list[reports.Report]]


async def _heartbeat(_: ContextTypes.DEFAULT_TYPE) -> None:
    """Nu face nimic; vezi schedule_reports."""


def schedule_reports(application: Application, settings: Settings, db: Database) -> None:
    def report_job(build: Builder):
        async def job(context: ContextTypes.DEFAULT_TYPE) -> None:
            day = reports.today(settings.timezone)
            built = await asyncio.to_thread(build, db, settings.allowed_user_id, day)
            await reports.send_reports(context.bot, settings.allowed_user_id, built)

        return job

    def at(hour: int) -> dt.time:
        return dt.time(hour, tzinfo=settings.timezone)

    queue = application.job_queue
    queue.run_daily(
        report_job(reports.build_daily), at(22), name="daily", job_kwargs=JOB_KWARGS
    )
    queue.run_daily(
        report_job(reports.build_weekly),
        at(21),
        days=(SUNDAY,),
        name="weekly",
        job_kwargs=JOB_KWARGS,
    )
    queue.run_monthly(
        report_job(reports.build_monthly),
        at(21),
        day=LAST_DAY,
        name="monthly",
        job_kwargs=JOB_KWARGS,
    )
    # Pe macOS ceasul monoton stă în sleep, deci un timer de ore ar suna cu tot atâta
    # întârziere. Trezirea la fiecare minut face scheduler-ul să reverifice ora reală.
    queue.run_repeating(
        _heartbeat,
        interval=60,
        name="heartbeat",
        job_kwargs={"misfire_grace_time": None, "coalesce": True},
    )
