import datetime as dt
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from telegram.ext import ApplicationBuilder

import reports
import scheduler
from config import Settings
from db import Database
from models import Category, Currency, ExpenseData

TZ = ZoneInfo("Europe/Chisinau")
USER = 42


@pytest.fixture
def db(tmp_path):
    database = Database(f"sqlite:///{tmp_path}/t.db")
    database.init()
    yield database
    database.close()


@pytest.fixture
def jobs(db):
    app = ApplicationBuilder().token("1:A").build()
    settings = Settings(telegram_token="1:A", allowed_user_id=USER, gemini_api_key="x")
    scheduler.schedule_reports(app, settings, db)
    return {job.name: job for job in app.job_queue.jobs()}


def next_run(job, *now) -> dt.datetime:
    return job.job.trigger.get_next_fire_time(None, dt.datetime(*now, tzinfo=TZ))


def chisinau(*args) -> dt.datetime:
    return dt.datetime(*args, tzinfo=TZ)


def test_daily_is_22_local_across_dst(jobs):
    # Ora de vară începe pe 29.03.2026 și se termină pe 25.10.2026.
    for day, utc_hour in [
        ((2026, 3, 28), 20), ((2026, 3, 29), 19), ((2026, 10, 24), 19), ((2026, 10, 25), 20),
    ]:  # fmt: skip
        run = next_run(jobs["daily"], *day, 12)
        assert run == chisinau(*day, 22)
        assert run.astimezone(dt.UTC).hour == utc_hour


def test_weekly_is_sunday_21_across_dst(jobs):
    run = next_run(jobs["weekly"], 2026, 3, 23)  # luni
    assert run == chisinau(2026, 3, 29, 21)
    assert run.weekday() == 6
    assert run.astimezone(dt.UTC).hour == 18
    assert next_run(jobs["weekly"], 2026, 3, 29, 21, 1) == chisinau(2026, 4, 5, 21)


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        ((2028, 2, 1), (2028, 2, 29, 21)),
        ((2027, 2, 1), (2027, 2, 28, 21)),
        ((2026, 4, 30, 12), (2026, 4, 30, 21)),
        ((2026, 12, 31, 21, 1), (2027, 1, 31, 21)),
    ],
)
def test_monthly_is_last_day_21(jobs, now, expected):
    assert next_run(jobs["monthly"], *now) == chisinau(*expected)


def test_late_reports_still_run_but_only_the_same_day(jobs):
    for name in ("daily", "weekly", "monthly"):
        job = jobs[name].job
        run = next_run(jobs[name], 2026, 5, 1)
        latest = run + dt.timedelta(seconds=job.misfire_grace_time)
        assert job.misfire_grace_time >= 3600
        assert latest.date() == run.date()
        assert job.coalesce


async def test_daily_job_sends_only_when_there_are_expenses(jobs, db, monkeypatch):
    day = dt.date(2026, 5, 10)
    monkeypatch.setattr(reports, "today", lambda tz: day)
    context = SimpleNamespace(bot=AsyncMock())

    await jobs["daily"].callback(context)
    assert context.bot.mock_calls == []

    db.add_expense(
        USER,
        ExpenseData(
            total_amount=45, currency=Currency.MDL, category=Category.OTHER,
            description="cafea", date=day,
        ),
    )  # fmt: skip
    for name in ("daily", "weekly", "monthly"):
        context.bot.reset_mock()
        await jobs[name].callback(context)
        context.bot.send_photo.assert_awaited_once()
        assert context.bot.send_photo.await_args.args[0] == USER
