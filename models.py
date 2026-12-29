"""Schema Pydantic (răspunsul Gemini) și modelele SQLAlchemy."""

from __future__ import annotations

import datetime as dt
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import (
    DDL,
    BigInteger,
    Date,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    event,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Currency(StrEnum):
    MDL = "MDL"
    EUR = "EUR"
    RON = "RON"
    USD = "USD"


class Category(StrEnum):
    FOOD_GROCERIES = "FOOD_GROCERIES"
    DINING_DELIVERY = "DINING_DELIVERY"
    TRANSPORT = "TRANSPORT"
    HEALTH_FITNESS = "HEALTH_FITNESS"
    ENTERTAINMENT = "ENTERTAINMENT"
    SHOPPING = "SHOPPING"
    BILLS_SUBSCRIPTIONS = "BILLS_SUBSCRIPTIONS"
    EDUCATION = "EDUCATION"
    OTHER = "OTHER"


CATEGORY_LABELS: dict[Category, str] = {
    Category.FOOD_GROCERIES: "Alimente",
    Category.DINING_DELIVERY: "Restaurante & livrări",
    Category.TRANSPORT: "Transport",
    Category.HEALTH_FITNESS: "Sănătate & sport",
    Category.ENTERTAINMENT: "Divertisment",
    Category.SHOPPING: "Cumpărături",
    Category.BILLS_SUBSCRIPTIONS: "Facturi & abonamente",
    Category.EDUCATION: "Educație",
    Category.OTHER: "Altele",
}

CATEGORY_EMOJI: dict[Category, str] = {
    Category.FOOD_GROCERIES: "🛒",
    Category.DINING_DELIVERY: "🍽️",
    Category.TRANSPORT: "🚕",
    Category.HEALTH_FITNESS: "💊",
    Category.ENTERTAINMENT: "🎬",
    Category.SHOPPING: "🛍️",
    Category.BILLS_SUBSCRIPTIONS: "🧾",
    Category.EDUCATION: "📚",
    Category.OTHER: "📦",
}


# --- Schema strictă pentru Gemini ------------------------------------------


class ExpenseItemData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    # Poate fi negativ: reducerile apar ca linii separate pe bon.
    price: float = Field(allow_inf_nan=False)


class ExpenseData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_amount: float = Field(gt=0, lt=10_000_000_000, allow_inf_nan=False)
    currency: Currency
    merchant: str | None = None
    category: Category
    description: str
    date: dt.date
    items: list[ExpenseItemData] = Field(default_factory=list)

    @field_validator("total_amount")
    @classmethod
    def _round_total(cls, value: float) -> float:
        value = round(value, 2)
        if value <= 0:
            raise ValueError("total_amount trebuie să fie cel puțin 0.01")
        return value

    @field_validator("merchant")
    @classmethod
    def _blank_merchant_is_none(cls, value: str | None) -> str | None:
        return (value.strip() or None) if value else None


# --- Tabele ----------------------------------------------------------------


class Base(DeclarativeBase):
    pass


class Expense(Base):
    __tablename__ = "expenses"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    total_amount: Mapped[float] = mapped_column(Numeric(12, 2, asdecimal=False))
    currency: Mapped[str] = mapped_column(String(3))
    merchant: Mapped[str | None] = mapped_column(String(255))
    category: Mapped[str] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(String(1000))
    date: Mapped[dt.date] = mapped_column(Date, index=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    items: Mapped[list[ExpenseItem]] = relationship(
        back_populates="expense", cascade="all, delete-orphan", lazy="selectin"
    )


class ExpenseItem(Base):
    __tablename__ = "expense_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    expense_id: Mapped[int] = mapped_column(
        ForeignKey("expenses.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    price: Mapped[float] = mapped_column(Numeric(12, 2, asdecimal=False))
    expense: Mapped[Expense] = relationship(back_populates="items")


# Supabase expune schema `public` prin API-ul lui REST. Cu RLS activ și fără politici,
# cheia publică nu vede nimic; botul se conectează ca proprietar și nu e afectat.
for _table in Base.metadata.sorted_tables:
    event.listen(
        _table,
        "after_create",
        DDL("ALTER TABLE %(fullname)s ENABLE ROW LEVEL SECURITY").execute_if(
            dialect="postgresql"
        ),
    )
