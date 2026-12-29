"""Acces la baza de date (SQLite implicit, PostgreSQL/Supabase opțional) și agregări.

API-ul este sincron; din codul async se apelează prin `asyncio.to_thread`.
"""

from __future__ import annotations

import calendar
import datetime as dt
import math
import unicodedata
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, StaticPool, create_engine, event, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from models import Base, Category, Currency, Expense, ExpenseData, ExpenseItem

# Cea mai mare valoare care încape în coloanele Numeric(12, 2).
MAX_AMOUNT = 9_999_999_999.99
TOP_MERCHANTS = 3

# Variantele vechi cu sedilă (ş, ţ) sunt aceleași litere ca ș, ț cu virgulă.
_CEDILLA_TO_COMMA = str.maketrans("şţ", "șț")


@dataclass(frozen=True)
class CategoryTotal:
    category: Category
    total: float
    count: int


@dataclass(frozen=True)
class MerchantTotal:
    merchant: str
    total: float
    count: int


@dataclass(frozen=True)
class PeriodSummary:
    """Totaluri pentru o singură valută, în intervalul inclusiv [start, end]."""

    currency: Currency
    start: dt.date
    end: dt.date
    total: float
    count: int
    by_category: list[CategoryTotal]
    by_day: dict[dt.date, float]
    top_merchants: list[MerchantTotal]


def day_range(d: dt.date) -> tuple[dt.date, dt.date]:
    return d, d


def week_range(d: dt.date) -> tuple[dt.date, dt.date]:
    """Luni–duminică."""
    monday = d - dt.timedelta(days=d.weekday())
    return monday, monday + dt.timedelta(days=6)


def month_range(d: dt.date) -> tuple[dt.date, dt.date]:
    last_day = calendar.monthrange(d.year, d.month)[1]
    return d.replace(day=1), d.replace(day=last_day)


def _sum(amounts: Iterable[float]) -> float:
    return round(math.fsum(amounts), 2)


def _clean(value: str, column: Any) -> str:
    """Curăță și scurtează textul: PostgreSQL refuză NUL și depășirea lungimii."""
    value = value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")
    return value.strip()[: column.type.length].rstrip()


def _merchant_key(merchant: str) -> str:
    folded = unicodedata.normalize("NFC", merchant).casefold()
    return " ".join(folded.translate(_CEDILLA_TO_COMMA).split())


def _create_engine(url: str) -> Engine:
    parsed = make_url(url)
    if parsed.get_backend_name() != "sqlite":
        # Poolerul Supabase în mod tranzacție nu suportă prepared statements.
        connect_args = (
            {"prepare_threshold": None} if parsed.get_driver_name() == "psycopg" else {}
        )
        return create_engine(parsed, pool_pre_ping=True, connect_args=connect_args)

    if parsed.database in (None, "", ":memory:"):
        # O singură conexiune, altfel fiecare thread ar vedea o bază goală.
        engine = create_engine(
            parsed, poolclass=StaticPool, connect_args={"check_same_thread": False}
        )
    else:
        engine = create_engine(parsed)

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(connection: Any, _record: Any) -> None:
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


class Database:
    def __init__(self, url: str) -> None:
        self._engine = _create_engine(url)
        # expire_on_commit=False: obiectele rămân utilizabile după închiderea sesiunii.
        self._session = sessionmaker(self._engine, expire_on_commit=False)

    def init(self) -> None:
        url = self._engine.url
        if (
            url.get_backend_name() == "sqlite"
            and url.database
            and url.database != ":memory:"
            and not url.database.startswith("file:")
        ):
            Path(url.database).parent.mkdir(parents=True, exist_ok=True)
        Base.metadata.create_all(self._engine)

    def close(self) -> None:
        self._engine.dispose()

    def add_expense(self, user_id: int, data: ExpenseData) -> Expense:
        columns = Expense.__table__.c
        item_name = ExpenseItem.__table__.c.name
        expense = Expense(
            user_id=user_id,
            total_amount=min(round(data.total_amount, 2), MAX_AMOUNT),
            currency=data.currency.value,
            merchant=_clean(data.merchant or "", columns.merchant) or None,
            category=data.category.value,
            description=_clean(data.description, columns.description),
            date=data.date,
            # O linie citită greșit (preț imposibil) nu trebuie să piardă tot bonul.
            items=[
                ExpenseItem(
                    name=_clean(item.name, item_name) or "?", price=round(item.price, 2)
                )
                for item in data.items
                if abs(round(item.price, 2)) <= MAX_AMOUNT
            ],
        )
        with self._session.begin() as session:
            session.add(expense)
            session.flush()
            session.refresh(expense, ["created_at"])
        return expense

    def get_expense(self, user_id: int, expense_id: int) -> Expense | None:
        with self._session() as session:
            return self._find(session, user_id, expense_id)

    def delete_expense(self, user_id: int, expense_id: int) -> bool:
        with self._session.begin() as session:
            expense = self._find(session, user_id, expense_id)
            if expense is None:
                return False
            session.delete(expense)
            return True

    def update_category(
        self, user_id: int, expense_id: int, category: Category
    ) -> Expense | None:
        with self._session.begin() as session:
            expense = self._find(session, user_id, expense_id)
            if expense is not None:
                expense.category = category.value
            return expense

    def recent_expenses(self, user_id: int, limit: int = 10) -> list[Expense]:
        query = (
            select(Expense)
            .where(Expense.user_id == user_id)
            .order_by(Expense.date.desc(), Expense.id.desc())
            .limit(limit)
        )
        with self._session() as session:
            return list(session.scalars(query))

    def summarize(
        self, user_id: int, start: dt.date, end: dt.date
    ) -> list[PeriodSummary]:
        """Câte un sumar pentru fiecare valută; valutele nu se adună între ele."""
        query = (
            select(Expense)
            .where(Expense.user_id == user_id, Expense.date.between(start, end))
            .order_by(Expense.date, Expense.id)
        )
        by_currency: dict[str, list[Expense]] = defaultdict(list)
        with self._session() as session:
            for expense in session.scalars(query):
                by_currency[expense.currency].append(expense)
        summaries = [
            _summarize_currency(Currency(currency), start, end, expenses)
            for currency, expenses in by_currency.items()
        ]
        return sorted(summaries, key=lambda s: (-s.count, s.currency.value))

    @staticmethod
    def _find(session: Session, user_id: int, expense_id: int) -> Expense | None:
        return session.scalar(
            select(Expense).where(Expense.id == expense_id, Expense.user_id == user_id)
        )


def _summarize_currency(
    currency: Currency, start: dt.date, end: dt.date, expenses: list[Expense]
) -> PeriodSummary:
    """`expenses` este nevid și ordonat cronologic."""
    categories: dict[str, list[float]] = defaultdict(list)
    days: dict[dt.date, list[float]] = defaultdict(list)
    merchants: dict[str, list[float]] = defaultdict(list)
    merchant_names: dict[str, str] = {}
    for expense in expenses:
        amount = expense.total_amount
        categories[expense.category].append(amount)
        days[expense.date].append(amount)
        if expense.merchant:
            key = _merchant_key(expense.merchant)
            merchants[key].append(amount)
            merchant_names[key] = expense.merchant  # se afișează cea mai recentă scriere

    by_category = [
        CategoryTotal(Category(name), _sum(amounts), len(amounts))
        for name, amounts in categories.items()
    ]
    top_merchants = [
        MerchantTotal(merchant_names[key], _sum(amounts), len(amounts))
        for key, amounts in merchants.items()
    ]
    all_days = (start + dt.timedelta(days=i) for i in range((end - start).days + 1))
    return PeriodSummary(
        currency=currency,
        start=start,
        end=end,
        total=_sum(expense.total_amount for expense in expenses),
        count=len(expenses),
        by_category=sorted(by_category, key=lambda c: (-c.total, c.category.value)),
        by_day={day: _sum(days.get(day, ())) for day in all_days},
        top_merchants=sorted(
            top_merchants, key=lambda m: (-m.total, -m.count, m.merchant)
        )[:TOP_MERCHANTS],
    )
