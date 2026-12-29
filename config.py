"""Configurare citită din variabile de mediu / `.env`."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from models import Currency

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_DATABASE_URL = "sqlite:///data/expenses.db"


class ConfigError(RuntimeError):
    """Configurare lipsă sau invalidă."""


@dataclass(frozen=True)
class Settings:
    telegram_token: str = field(repr=False)
    allowed_user_id: int
    gemini_api_key: str = field(repr=False)
    gemini_model: str = DEFAULT_GEMINI_MODEL
    database_url: str = field(default=DEFAULT_DATABASE_URL, repr=False)
    timezone: ZoneInfo = ZoneInfo("Europe/Chisinau")
    default_currency: Currency = Currency.MDL
    port: int | None = None  # setat de Render; fără el nu pornește endpoint-ul HTTP


def normalize_database_url(url: str) -> str:
    """Supabase/Heroku dau `postgres://`; SQLAlchemy are nevoie de driver explicit."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url.removeprefix(prefix)
    return url


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ConfigError(f"Lipsește variabila {name} (vezi .env.example)")
    return value


def _optional(name: str, default: str) -> str:
    return os.getenv(name, "").strip() or default


def load_settings() -> Settings:
    load_dotenv()
    raw_user_id = _required("TELEGRAM_ALLOWED_USER_ID")
    try:
        user_id = int(raw_user_id)
    except ValueError as exc:
        raise ConfigError("TELEGRAM_ALLOWED_USER_ID trebuie să fie un număr") from exc

    raw_currency = _optional("DEFAULT_CURRENCY", "MDL").upper()
    try:
        currency = Currency(raw_currency)
    except ValueError as exc:
        raise ConfigError(
            f"DEFAULT_CURRENCY invalid; valori: {', '.join(Currency)}"
        ) from exc

    raw_tz = _optional("TIMEZONE", "Europe/Chisinau")
    try:
        timezone = ZoneInfo(raw_tz)
    except (KeyError, ValueError, OSError) as exc:
        raise ConfigError(f"TIMEZONE invalid: {raw_tz}") from exc

    raw_port = _optional("PORT", "")
    if raw_port and not raw_port.isdecimal():
        raise ConfigError("PORT trebuie să fie un număr")

    return Settings(
        telegram_token=_required("TELEGRAM_BOT_TOKEN"),
        allowed_user_id=user_id,
        gemini_api_key=_required("GEMINI_API_KEY"),
        gemini_model=_optional("GEMINI_MODEL", DEFAULT_GEMINI_MODEL),
        database_url=normalize_database_url(
            _optional("DATABASE_URL", DEFAULT_DATABASE_URL)
        ),
        timezone=timezone,
        default_currency=currency,
        port=int(raw_port) if raw_port else None,
    )
