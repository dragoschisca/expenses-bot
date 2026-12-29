import pytest

import config
from config import ConfigError, load_settings, normalize_database_url
from models import Currency

REQUIRED = {
    "TELEGRAM_BOT_TOKEN": "test-telegram-token",
    "TELEGRAM_ALLOWED_USER_ID": "12345",
    "GEMINI_API_KEY": "test-gemini-key",
}
OPTIONAL = ("GEMINI_MODEL", "DATABASE_URL", "TIMEZONE", "DEFAULT_CURRENCY")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.setattr(config, "load_dotenv", lambda *a, **k: False)
    for name in OPTIONAL:
        monkeypatch.delenv(name, raising=False)
    for name, value in REQUIRED.items():
        monkeypatch.setenv(name, value)


def test_defaults():
    settings = load_settings()
    assert settings.telegram_token == "test-telegram-token"
    assert settings.allowed_user_id == 12345
    assert settings.gemini_api_key == "test-gemini-key"
    assert settings.gemini_model == config.DEFAULT_GEMINI_MODEL
    assert settings.database_url == config.DEFAULT_DATABASE_URL
    assert settings.timezone.key == "Europe/Chisinau"
    assert settings.default_currency is Currency.MDL


def test_overrides(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "other-model")
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@host/db")
    monkeypatch.setenv("TIMEZONE", "Europe/Bucharest")
    monkeypatch.setenv("DEFAULT_CURRENCY", "ron")
    settings = load_settings()
    assert settings.gemini_model == "other-model"
    assert settings.database_url == "postgresql+psycopg://u:p@host/db"
    assert settings.timezone.key == "Europe/Bucharest"
    assert settings.default_currency is Currency.RON


@pytest.mark.parametrize("name", REQUIRED)
@pytest.mark.parametrize("value", [None, "", "  "])
def test_missing_required(monkeypatch, name, value):
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)
    with pytest.raises(ConfigError, match=name):
        load_settings()


@pytest.mark.parametrize("name", OPTIONAL)
def test_blank_optional_uses_default(monkeypatch, name):
    expected = load_settings()
    monkeypatch.setenv(name, " ")
    assert load_settings() == expected


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("TELEGRAM_ALLOWED_USER_ID", "@username"),
        ("DEFAULT_CURRENCY", "GBP"),
        ("TIMEZONE", "Europe/Nowhere"),
        ("TIMEZONE", "../etc/passwd"),
    ],
)
def test_invalid_values(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigError, match=name):
        load_settings()


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgres://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
        ("postgresql://u:p@h/db?sslmode=require", "postgresql+psycopg://u:p@h/db?sslmode=require"),
        ("postgresql+psycopg://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
        ("sqlite:///data/expenses.db", "sqlite:///data/expenses.db"),
    ],
)
def test_normalize_database_url(url, expected):
    assert normalize_database_url(url) == expected


def test_repr_hides_secrets(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgres://u:db-secret@h/db")
    text = repr(load_settings())
    for secret in ("test-telegram-token", "test-gemini-key", "db-secret"):
        assert secret not in text
