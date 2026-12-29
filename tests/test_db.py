from __future__ import annotations

import datetime as dt
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import func, select, text

import db as db_module
from db import Database, day_range, month_range, week_range
from models import Category, Currency, ExpenseData, ExpenseItem

USER = 7_000_000_000  # ID-urile Telegram depășesc 32 de biți
OTHER_USER = 2
D = dt.date


@pytest.fixture
def db(tmp_path):
    database = Database(f"sqlite:///{tmp_path}/nou/expenses.db")
    database.init()
    yield database
    database.close()


def add(db, amount, day=D(2026, 3, 4), *, user=USER, **fields):
    data = {
        "total_amount": amount,
        "currency": "MDL",
        "category": "OTHER",
        "description": "test",
        "date": day,
        **fields,
    }
    return db.add_expense(user, ExpenseData(**data))


def item_count(db):
    with db._session() as session:
        return session.scalar(select(func.count()).select_from(ExpenseItem))


# --- Intervale ---


def test_day_range():
    assert day_range(D(2026, 3, 4)) == (D(2026, 3, 4), D(2026, 3, 4))


@pytest.mark.parametrize("day", [D(2026, 12, 28), D(2026, 12, 31), D(2027, 1, 3)])
def test_week_range_crosses_year_end(day):
    assert week_range(day) == (D(2026, 12, 28), D(2027, 1, 3))


@pytest.mark.parametrize(
    ("day", "last"),
    [
        (D(2028, 2, 10), D(2028, 2, 29)),
        (D(2026, 2, 28), D(2026, 2, 28)),
        (D(2026, 12, 31), D(2026, 12, 31)),
        (D(2026, 4, 1), D(2026, 4, 30)),
    ],
)
def test_month_range(day, last):
    assert month_range(day) == (last.replace(day=1), last)


# --- Agregări ---


@pytest.mark.parametrize(
    ("bounds", "inside", "outside"),
    [
        (day_range(D(2026, 3, 4)), [D(2026, 3, 4)], [D(2026, 3, 3), D(2026, 3, 5)]),
        (
            week_range(D(2026, 12, 31)),
            [D(2026, 12, 28), D(2026, 12, 31), D(2027, 1, 1), D(2027, 1, 3)],
            [D(2026, 12, 27), D(2027, 1, 4)],
        ),
        (
            month_range(D(2028, 2, 15)),
            [D(2028, 2, 1), D(2028, 2, 29)],
            [D(2028, 1, 31), D(2028, 3, 1)],
        ),
    ],
    ids=["zi", "saptamana", "luna"],
)
def test_period_includes_boundaries_only(db, bounds, inside, outside):
    for day in inside:
        add(db, 10, day)
    for day in outside:
        add(db, 1000, day)

    [summary] = db.summarize(USER, *bounds)

    assert (summary.start, summary.end) == bounds
    assert (summary.total, summary.count) == (10 * len(inside), len(inside))
    assert {day for day, total in summary.by_day.items() if total} == set(inside)


def test_by_day_is_zero_filled_and_ordered(db):
    add(db, 5, D(2026, 3, 4))
    add(db, 7, D(2026, 3, 4))
    [summary] = db.summarize(USER, *week_range(D(2026, 3, 4)))
    assert list(summary.by_day.items()) == [
        (D(2026, 3, day), 12.0 if day == 4 else 0.0) for day in range(2, 9)
    ]


def test_empty_period(db):
    assert db.summarize(USER, D(2026, 1, 1), D(2026, 1, 31)) == []


def test_by_category_sorted_with_counts_and_rounded(db):
    add(db, 0.1, category="TRANSPORT")
    add(db, 0.2, category="TRANSPORT")
    add(db, 50, category="SHOPPING")
    [summary] = db.summarize(USER, *day_range(D(2026, 3, 4)))
    assert [(c.category, c.total, c.count) for c in summary.by_category] == [
        (Category.SHOPPING, 50.0, 1),
        (Category.TRANSPORT, 0.3, 2),
    ]
    assert summary.total == 50.3


def test_currencies_are_never_mixed(db):
    add(db, 1000, currency="USD")
    add(db, 20, currency="EUR", merchant="Shop")
    add(db, 100, merchant="Shop")
    add(db, 200)
    summaries = db.summarize(USER, *day_range(D(2026, 3, 4)))
    # Întâi după numărul de cheltuieli, apoi după codul valutei.
    assert [(s.currency, s.total, s.count) for s in summaries] == [
        (Currency.MDL, 300.0, 2),
        (Currency.EUR, 20.0, 1),
        (Currency.USD, 1000.0, 1),
    ]
    assert [m.total for m in summaries[1].top_merchants] == [20.0]


def test_top_merchants(db):
    for merchant, amount in [
        ("ȘTEFAN Țuică", 10),
        ("ștefan țuică", 20),
        ("Ştefan  ţuică", 30),  # sedilă + spațiu dublu
        ("Linella", 50),
        ("Kaufland", 40),
        ("Prea mic", 5),
        (None, 999),
    ]:
        add(db, amount, merchant=merchant)
    [summary] = db.summarize(USER, *day_range(D(2026, 3, 4)))
    assert [(m.merchant, m.total, m.count) for m in summary.top_merchants] == [
        ("Ştefan  ţuică", 60.0, 3),
        ("Linella", 50.0, 1),
        ("Kaufland", 40.0, 1),
    ]


# --- CRUD ---


def test_add_and_get_are_usable_detached(db):
    created = add(
        db,
        45.5,
        merchant="Linella",
        items=[{"name": "Pâine", "price": 50}, {"name": "Reducere", "price": -4.5}],
    )
    assert created.created_at is not None
    loaded = db.get_expense(USER, created.id)
    for expense in (created, loaded):
        assert (expense.user_id, expense.total_amount) == (USER, 45.5)
        assert [(i.name, i.price) for i in expense.items] == [
            ("Pâine", 50.0),
            ("Reducere", -4.5),
        ]


def test_oversized_values_do_not_break_insert(db):
    created = add(
        db,
        9_999_999_999.999,
        merchant="m" * 300,
        description="a\x00" + "d" * 2000,
        items=[
            {"name": "n" * 300, "price": 1},
            {"name": "\x00", "price": 2},
            {"name": "cod de bare", "price": 5_941_234_567_890},
        ],
    )
    loaded = db.get_expense(USER, created.id)
    assert loaded.total_amount == db_module.MAX_AMOUNT
    assert (len(loaded.merchant), len(loaded.description)) == (255, 1000)
    assert "\x00" not in loaded.description
    assert [(len(i.name), i.price) for i in loaded.items] == [(255, 1.0), (1, 2.0)]


def test_delete_removes_items(db):
    kept = add(db, 1, items=[{"name": "a", "price": 1}])
    gone = add(db, 2, items=[{"name": "b", "price": 1}, {"name": "c", "price": 1}])
    assert db.delete_expense(USER, gone.id) is True
    assert db.get_expense(USER, gone.id) is None
    assert item_count(db) == 1
    assert db.delete_expense(USER, gone.id) is False
    assert db.get_expense(USER, kept.id) is not None


def test_sqlite_foreign_keys_cascade_in_raw_sql(db):
    add(db, 1, items=[{"name": "a", "price": 1}])
    with db._engine.begin() as connection:
        connection.execute(text("DELETE FROM expenses"))
    assert item_count(db) == 0


def test_update_category(db):
    expense = add(db, 1, items=[{"name": "a", "price": 1}])
    updated = db.update_category(USER, expense.id, Category.EDUCATION)
    assert updated.category == Category.EDUCATION
    assert [i.name for i in updated.items] == ["a"]
    assert db.get_expense(USER, expense.id).category == Category.EDUCATION
    assert db.update_category(USER, 12345, Category.OTHER) is None


def test_recent_expenses_order_and_limit(db):
    old = add(db, 1, D(2026, 1, 1))
    first = add(db, 2, D(2026, 3, 1))
    second = add(db, 3, D(2026, 3, 1))
    backdated = add(db, 4, D(2026, 2, 1))
    ids = [e.id for e in db.recent_expenses(USER)]
    assert ids == [second.id, first.id, backdated.id, old.id]
    assert [e.id for e in db.recent_expenses(USER, limit=2)] == ids[:2]


def test_users_are_isolated(db):
    foreign = add(db, 99, user=OTHER_USER)
    assert db.get_expense(USER, foreign.id) is None
    assert db.update_category(USER, foreign.id, Category.EDUCATION) is None
    assert db.delete_expense(USER, foreign.id) is False
    assert db.recent_expenses(USER) == []
    assert db.summarize(USER, D(2026, 1, 1), D(2026, 12, 31)) == []
    assert db.get_expense(OTHER_USER, foreign.id).category == Category.OTHER


# --- Conexiuni ---


def test_usable_from_several_threads(db):
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: add(db, 1), range(40)))
    [summary] = db.summarize(USER, *day_range(D(2026, 3, 4)))
    assert summary.count == 40


def test_in_memory_database_is_shared_between_threads():
    database = Database("sqlite://")
    database.init()
    with ThreadPoolExecutor(1) as pool:
        pool.submit(add, database, 1).result()
    assert len(database.recent_expenses(USER)) == 1
    database.close()


def test_postgres_engine_options(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        db_module, "create_engine", lambda url, **kwargs: captured.update(kwargs)
    )
    db_module._create_engine("postgresql+psycopg://u:p@localhost/x")
    assert captured == {
        "pool_pre_ping": True,
        "connect_args": {"prepare_threshold": None},
    }
