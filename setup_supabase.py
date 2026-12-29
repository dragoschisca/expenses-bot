"""Leagă botul de Supabase: cere parola, testează conexiunea, scrie DATABASE_URL în .env."""

import re
import sys
from getpass import getpass
from pathlib import Path
from urllib.parse import quote

from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import OperationalError

from config import normalize_database_url

USER = "postgres.rwbibllgfymrrifjowpm"
HOST = "aws-1-eu-central-1.pooler.supabase.com"
ENV_FILE = Path(__file__).with_name(".env")


def save(url: str, env_file: Path = ENV_FILE) -> None:
    text = env_file.read_text(encoding="utf-8")
    line = f"DATABASE_URL={url}"
    # Funcție, nu șir: parola nu trebuie interpretată ca șablon regex.
    text, count = re.subn(r"(?m)^DATABASE_URL=.*$", lambda _: line, text)
    if not count:
        text = f"{text.rstrip()}\n{line}\n"
    env_file.write_text(text, encoding="utf-8")


def main() -> None:
    if not ENV_FILE.exists():
        sys.exit("Lipsește .env. Copiază întâi .env.example ca .env.")
    password = getpass("Parola bazei de date Supabase (nu se afișează): ").strip()
    if not password:
        sys.exit("Nu ai introdus nicio parolă.")
    url = f"postgresql://{USER}:{quote(password, safe='')}@{HOST}:5432/postgres?sslmode=require"
    engine = create_engine(normalize_database_url(url), connect_args={"connect_timeout": 10})
    try:
        tables = set(inspect(engine).get_table_names())
    except OperationalError as exc:
        if "password authentication failed" in str(exc):
            sys.exit("Parolă greșită. Nu am modificat .env.")
        sys.exit("Nu m-am putut conecta la Supabase. Verifică rețeaua. Nu am modificat .env.")
    finally:
        engine.dispose()
    if not {"expenses", "expense_items"} <= tables:
        sys.exit("Conectat, dar lipsesc tabelele botului. Nu am modificat .env.")
    save(url)
    print("Conexiune reușită. DATABASE_URL a fost salvat în .env.")


if __name__ == "__main__":
    main()
