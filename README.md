# Bot Telegram pentru cheltuieli

Bot personal care înregistrează cheltuielile din poze cu bonuri sau din mesaje scurte și trimite rapoarte cu grafice PNG la final de zi, săptămână și lună.

- **Text sau poză:** „cafea 45 lei”, „glovo sushi 320 mdl” sau fotografia unui bon. Gemini extrage suma, moneda, magazinul, categoria, data și produsele.
- **Corectare rapidă:** fiecare confirmare are butoanele „Șterge” și „Schimbă categoria”.
- **Privat:** răspunde doar utilizatorului din `TELEGRAM_ALLOWED_USER_ID`.
- **Stocare:** SQLite local, implicit, sau PostgreSQL / Supabase.

**Monede.** Botul acceptă MDL, EUR, RON și USD. Sumele în monede diferite nu se adună și nu se convertesc: fiecare monedă are totalul și graficul ei. „Lei” înseamnă moneda din `DEFAULT_CURRENCY` (implicit MDL); pentru lei românești scrie „ron”.

## 1. Obține datele de acces

### Token-ul Telegram

1. Deschide [@BotFather](https://t.me/BotFather) în Telegram și trimite `/newbot`.
2. Alege un nume, apoi un username care se termină în `bot`.
3. Copiază token-ul primit. Oricine îl are poate controla botul; dacă ajunge public, revocă-l cu `/revoke`.

### ID-ul tău de Telegram

Trimite un mesaj lui [@userinfobot](https://t.me/userinfobot) și copiază numărul de la `Id`. Este un număr, nu numele tău de utilizator.

### Cheia Gemini

Intră pe [Google AI Studio](https://aistudio.google.com/apikey), autentifică-te și creează o cheie API.

## 2. Configurează `.env`

În folderul proiectului:

```bash
cp .env.example .env
```

În Windows PowerShell: `Copy-Item .env.example .env`.

Completează cele trei variabile obligatorii. Pune comentariile pe rânduri separate, nu după valori.

| Variabilă | Obligatorie | Implicit | Rol |
|---|---|---|---|
| `TELEGRAM_BOT_TOKEN` | da | – | Token-ul de la BotFather |
| `TELEGRAM_ALLOWED_USER_ID` | da | – | Singurul utilizator acceptat |
| `GEMINI_API_KEY` | da | – | Cheia Gemini API |
| `GEMINI_MODEL` | nu | `gemini-3.5-flash-lite` | Modelul Gemini |
| `DATABASE_URL` | nu | `sqlite:///data/expenses.db` | Baza de date |
| `TIMEZONE` | nu | `Europe/Chisinau` | Fusul orar al rapoartelor |
| `DEFAULT_CURRENCY` | nu | `MDL` | Moneda pentru „lei” sau când nu e precizată |

**De ce nu `gemini-2.5-flash`?** Modelul a fost închis la 1 decembrie 2026, iar cererile către el sunt redirecționate către `gemini-3.5-flash-lite`. De aceea, acesta este modelul implicit. Îl poți schimba din `GEMINI_MODEL`.

## 3. Pornește botul

Alege **una** dintre variante, apoi deschide conversația cu botul și apasă **Start** (`/start`). Până atunci, Telegram nu îi permite să îți scrie.

### Cu Docker

Ai nevoie de Docker cu Compose.

```bash
docker compose up -d --build
docker compose logs -f
```

| Acțiune | Comandă |
|---|---|
| Oprire | `docker compose down` |
| Aplicarea modificărilor din `.env` | `docker compose up -d` |
| Copie a bazei SQLite în `./backup` | `docker compose stop`, apoi `docker compose cp bot:/app/data ./backup`, apoi `docker compose start` |

Baza SQLite stă în volumul `bot-data` și se păstrează la oprire și la reconstruirea imaginii. **`docker compose down -v` șterge volumul, deci și toate cheltuielile.**

### Direct în `venv`

Ai nevoie de Python 3.12 sau mai nou.

macOS / Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python bot.py
```

Windows (PowerShell):

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python bot.py
```

Dacă PowerShell blochează activarea, sari peste ea și folosește direct `.\.venv\Scripts\python.exe` în loc de `python` (de exemplu, `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`).

Botul rulează cât timp terminalul e deschis; îl oprești cu `Ctrl+C`. Baza de date se creează în `data/expenses.db`.

## Comenzi

| Comandă | Rezultat |
|---|---|
| `/start`, `/help` | Instrucțiuni și lista comenzilor |
| `/azi` | Totalul și graficul zilei |
| `/saptamana` | Totalul săptămânii, comparația cu săptămâna trecută și graficul |
| `/luna` | Totalul lunii, graficul pe categorii și top 3 magazine |
| `/istoric` | Ultimele 10 cheltuieli |
| `/categorii` | Rezumatul pe categorii din luna curentă |

## Rapoarte automate

Orele sunt în fusul orar din `TIMEZONE`.

| Raport | Când | Conținut |
|---|---|---|
| Zilnic | în fiecare zi, 22:00 | Sumar și grafic donut pe categorii, doar dacă ai cheltuieli în ziua respectivă |
| Săptămânal | duminică, 21:00 | Total față de săptămâna trecută, bare pentru luni–duminică și distribuția pe categorii |
| Lunar | ultima zi a lunii, 21:00 | Total, grafic donut pe categorii și top 3 magazine/servicii |

Primești câte un raport pentru fiecare monedă folosită.

## PostgreSQL / Supabase (opțional)

Setează `DATABASE_URL` în `.env`:

```dotenv
DATABASE_URL=postgresql://UTILIZATOR:PAROLA@HOST:5432/postgres?sslmode=require
```

Tabelele se creează la prima pornire, cu Row Level Security activat, ca să nu poată fi citite cu cheia publică Supabase. Cheltuielile existente în SQLite nu se mută automat.

- În Supabase, copiază URL-ul din **Connect**. Alege **Session pooler** (portul 5432) dacă rețeaua ta nu are IPv6; conexiunea directă folosește implicit IPv6. Botul nu folosește prepared statements, deci ar trebui să meargă și **Transaction pooler** (portul 6543).
- **Codifică URL caracterele speciale din parolă:** `@` devine `%40`, `#` devine `%23`, `/` devine `%2F`, `$` devine `%24`. Poți codifica parola fără să rămână în istoricul terminalului:

```bash
python3 -c "from getpass import getpass; from urllib.parse import quote; print(quote(getpass('Parola: '), safe=''))"
```

## Găzduire gratuită: Render + UptimeRobot

Necesită Supabase: discul Render se golește la fiecare repornire, deci SQLite ar pierde datele.

1. Urcă proiectul într-un repository GitHub **privat**. `.env` este exclus din Git.
2. În Render: **New → Blueprint**, alege repository-ul și completează cele patru secrete cerute, cu valorile din `.env`.
3. **Oprește botul local** înainte de pornirea celui din Render: un token poate fi folosit de o singură instanță.
4. În UptimeRobot, adaugă un monitor **HTTP(s)** către adresa `https://….onrender.com/`, la 5 sau 10 minute. Render adoarme serviciul gratuit după 15 minute fără trafic.

Planul gratuit are 750 de ore pe lună per workspace, cât pentru un singur serviciu pornit permanent. Render poate reporni oricând un serviciu gratuit; dacă se întâmplă chiar la ora unui raport, acela poate lipsi.

## Teste

În mediul `venv` activat:

```bash
pip install -r requirements-dev.txt
python -m pytest
```

## Structura proiectului

```text
bot.py               punctul de intrare, comenzile și butoanele
config.py            citirea și validarea variabilelor din .env
models.py            schema Pydantic și tabelele SQLAlchemy
db.py                salvarea și agregarea cheltuielilor
gemini_service.py    extragerea datelor din texte și poze
charts.py            graficele PNG
reports.py           textul și graficele rapoartelor
scheduler.py         programarea rapoartelor automate
health.py            endpoint HTTP pentru Render / UptimeRobot
setup_supabase.py    leagă .env de proiectul Supabase
render.yaml          configurarea pentru Render
tests/               testele unitare
```

## Confidențialitate

- Mesajele și pozele cu bonuri trec prin Telegram și sunt trimise la **Gemini API (Google)** pentru analiză. În planul gratuit, Google poate folosi conținutul pentru a-și îmbunătăți produsele; vezi [termenii Gemini API](https://ai.google.dev/gemini-api/terms). Nu trimite poze cu date sensibile.
- Cheltuielile extrase se salvează în baza ta de date: local cu SQLite sau la furnizorul ales prin `DATABASE_URL`.
- Fișierul `.env` conține secrete. Este exclus din Git și din imaginea Docker; nu îl distribui.

## Probleme frecvente

| Problemă | Soluție |
|---|---|
| `Conflict: terminated by other getUpdates request` | Același token e folosit de două instanțe. Oprește una (de exemplu, Docker sau `venv`). |
| Botul nu răspunde | Verifică `TELEGRAM_ALLOWED_USER_ID`: mesajele altor utilizatori sunt ignorate fără răspuns. Apoi verifică logurile. |
| Nu vin rapoartele automate | Botul trebuie să ruleze la ora raportului, iar calculatorul să nu fie în sleep. Verifică `TIMEZONE` și că ai apăsat `/start`. Pentru un raport ratat, folosește `/azi`, `/saptamana` sau `/luna`. |
| `Lipsește variabila …` | Completează variabila în `.env`, apoi repornește botul. |
| Eroare de la Gemini | Verifică `GEMINI_API_KEY`, limitele contului în AI Studio și numele din `GEMINI_MODEL`. |
| Bon citit greșit | Șterge înregistrarea și trimite o poză mai clară, cu totalul vizibil, sau scrie suma ca text. |
| Nu se conectează la PostgreSQL | Verifică parola codificată URL, hostul și, la Supabase, varianta Session pooler. |
