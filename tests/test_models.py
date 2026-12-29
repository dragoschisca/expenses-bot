import json
from datetime import date

import pytest
from pydantic import ValidationError
from sqlalchemy import create_mock_engine

from models import CATEGORY_EMOJI, CATEGORY_LABELS, Base, Category, Currency, ExpenseData


def payload(**overrides):
    return {
        "total_amount": 145.5,
        "currency": "MDL",
        "merchant": "Linella",
        "category": "FOOD_GROCERIES",
        "description": "Cumpărături",
        "date": "2026-03-14",
        "items": [{"name": "Lapte", "price": 22.5}],
    } | overrides


def test_valid_payload():
    data = ExpenseData.model_validate(payload())
    assert data.total_amount == 145.5
    assert data.currency is Currency.MDL
    assert data.category is Category.FOOD_GROCERIES
    assert data.date == date(2026, 3, 14)
    assert data.items[0].name == "Lapte"


def test_json_shape_round_trips():
    assert json.loads(ExpenseData.model_validate(payload()).model_dump_json()) == payload()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("currency", "GBP"),
        ("currency", "lei"),
        ("category", "FOOD"),
        ("total_amount", 0),
        ("total_amount", -5),
        ("total_amount", 0.001),
        ("total_amount", float("nan")),
        ("total_amount", float("inf")),
        ("total_amount", 10_000_000_000),
        ("total_amount", None),
        ("date", "14.03.2026"),
        ("date", "2026-02-30"),
        ("date", ""),
        ("description", None),
        ("items", [{"name": "", "price": 1}]),
        ("items", [{"name": "Lapte"}]),
        ("items", [{"name": "Lapte", "price": float("nan")}]),
        ("items", [{"name": "Lapte", "price": 1, "qty": 2}]),
        ("unknown", "x"),
    ],
)
def test_invalid_payload(field, value):
    with pytest.raises(ValidationError) as exc:
        ExpenseData.model_validate(payload(**{field: value}))
    assert {error["loc"][0] for error in exc.value.errors()} == {field}


@pytest.mark.parametrize(
    "field", ["total_amount", "currency", "category", "description", "date"]
)
def test_required_fields(field):
    data = payload()
    del data[field]
    with pytest.raises(ValidationError):
        ExpenseData.model_validate(data)


@pytest.mark.parametrize(
    ("raw", "expected"), [(None, None), ("", None), ("  ", None), (" Glovo ", "Glovo")]
)
def test_merchant_normalisation(raw, expected):
    assert ExpenseData.model_validate(payload(merchant=raw)).merchant == expected


def test_total_is_rounded_and_discount_items_allowed():
    data = ExpenseData.model_validate(
        payload(total_amount=10.126, items=[{"name": "Reducere", "price": -3.5}])
    )
    assert data.total_amount == 10.13
    assert data.items[0].price == -3.5


def test_items_default_to_empty_list():
    data = payload()
    del data["items"]
    assert ExpenseData.model_validate(data).items == []


def test_every_category_has_label_and_emoji():
    assert set(CATEGORY_LABELS) == set(CATEGORY_EMOJI) == set(Category)


def test_postgres_tables_get_row_level_security():
    statements: list[str] = []
    engine = create_mock_engine(
        "postgresql+psycopg://",
        lambda sql, *_, **__: statements.append(str(sql.compile(dialect=engine.dialect))),
    )
    Base.metadata.create_all(engine, checkfirst=False)
    rls = [s for s in statements if "ENABLE ROW LEVEL SECURITY" in s]
    assert len(rls) == len(Base.metadata.tables)
