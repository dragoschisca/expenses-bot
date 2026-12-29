# Telegram expense bot

A personal bot that logs expenses from receipt photos, voice messages or short texts and sends reports with PNG charts at the end of each day, week and month. The bot's interface is in Romanian.

- **Text, voice or photo:** "cafea 45 lei", "glovo sushi 320 mdl", a voice message or a photo of a receipt. Gemini extracts the amount, currency, merchant, category, date and items.
- **Voice messages:** say, for example, "am dat 45 de lei pe o cafea la Tucano". The limit is 60 seconds and one expense per message. The confirmation shows what the bot heard ("Am auzit: …"), so you can check the amount. If the amount is not clear, nothing is saved.
- **Quick fixes:** every confirmation has two buttons, "Șterge" (delete) and "Schimbă categoria" (change category).
- **Private:** it only responds to the user set in `TELEGRAM_ALLOWED_USER_ID`.
- **Storage:** local SQLite by default, or PostgreSQL / Supabase.

**Currencies.** The bot supports MDL, EUR, RON and USD. Amounts in different currencies are never added together or converted: each currency gets its own total and chart. "Lei" means the currency in `DEFAULT_CURRENCY` (MDL by default); for Romanian lei, write "ron".

## 1. Get your credentials

### Telegram token

1. Open [@BotFather](https://t.me/BotFather) in Telegram and send `/newbot`.
2. Choose a name, then a username ending in `bot`.
3. Copy the token. Anyone who has it can control the bot; if it leaks, revoke it with `/revoke`.

### Your Telegram ID

Send a message to [@userinfobot](https://t.me/userinfobot) and copy the number next to `Id`. It is a number, not your username.

### Gemini key

Sign in to [Google AI Studio](https://aistudio.google.com/apikey) and create an API key.

## 2. Configure `.env`

In the project folder:

```bash
cp .env.example .env
```

In Windows PowerShell: `Copy-Item .env.example .env`.

Fill in the three required variables. Put comments on their own lines, not after values.

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `TELEGRAM_BOT_TOKEN` | yes | – | Token from BotFather |
| `TELEGRAM_ALLOWED_USER_ID` | yes | – | The only user the bot accepts |
| `GEMINI_API_KEY` | yes | – | Gemini API key |
| `GEMINI_MODEL` | no | `gemini-3.5-flash-lite` | Gemini model |
| `DATABASE_URL` | no | `sqlite:///data/expenses.db` | Database |
| `TIMEZONE` | no | `Europe/Chisinau` | Time zone for reports |
| `DEFAULT_CURRENCY` | no | `MDL` | Currency for "lei" or when none is given |
| `PORT` | no | – | Starts the HTTP health endpoint; Render sets it automatically |

**Why not `gemini-2.5-flash`?** It was shut down on 1 December 2026, and requests to it are redirected to `gemini-3.5-flash-lite`, so that is the default here. You can change it with `GEMINI_MODEL`.

## 3. Start the bot

Pick **one** of the options below, then open the chat with your bot and press **Start** (`/start`). Until you do, Telegram does not let it message you.

### With Docker

You need Docker with Compose.

```bash
docker compose up -d --build
docker compose logs -f
```

| Action | Command |
|---|---|
| Stop | `docker compose down` |
| Apply changes to `.env` | `docker compose up -d` |
| Copy the SQLite database to `./backup` | `docker compose stop`, then `docker compose cp bot:/app/data ./backup`, then `docker compose start` |

The SQLite database lives in the `bot-data` volume and survives stops and image rebuilds. **`docker compose down -v` deletes the volume and all your expenses with it.**

### Directly in a `venv`

You need Python 3.12 or newer.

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

If PowerShell blocks activation, skip it and use `.\.venv\Scripts\python.exe` instead of `python` (for example, `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`).

The bot runs while the terminal is open; stop it with `Ctrl+C`. The database is created in `data/expenses.db`.

## Commands

| Command | Result |
|---|---|
| `/start`, `/help` | Instructions and the list of commands |
| `/azi` | Today's total and chart |
| `/saptamana` | This week's total, comparison with last week, and chart |
| `/luna` | This month's total, category chart and top 3 merchants |
| `/istoric` | Last 10 expenses |
| `/categorii` | This month's summary by category |

## Automatic reports

Times are in the `TIMEZONE` time zone.

| Report | When | Contents |
|---|---|---|
| Daily | every day, 22:00 | Summary and donut chart by category, only if there were expenses that day |
| Weekly | Sunday, 21:00 | Total compared with last week, bars for Monday–Sunday, and category breakdown |
| Monthly | last day of the month, 21:00 | Total, donut chart by category and top 3 merchants/services |

You get one report for each currency you used.

## PostgreSQL / Supabase (optional)

Set `DATABASE_URL` in `.env`:

```dotenv
DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/postgres?sslmode=require
```

Tables are created on first start with Row Level Security enabled, so they cannot be read with the public Supabase key. Expenses already in SQLite are not moved automatically.

- In Supabase, copy the URL from **Connect**. Choose **Session pooler** (port 5432) if your network has no IPv6; the direct connection uses IPv6 by default. The bot does not use prepared statements, so **Transaction pooler** (port 6543) should work too.
- **URL-encode special characters in the password:** `@` becomes `%40`, `#` becomes `%23`, `/` becomes `%2F`, `$` becomes `%24`. To encode the password without leaving it in your shell history:

```bash
python3 -c "from getpass import getpass; from urllib.parse import quote; print(quote(getpass('Password: '), safe=''))"
```

`setup_supabase.py` does this for you: it asks for the password, tests the connection and writes `DATABASE_URL` to `.env`. It is tied to one Supabase project, so change `USER` and `HOST` in the file to use another.

## Free hosting: Render + UptimeRobot

This requires Supabase: Render's disk is wiped on every restart, so SQLite would lose your data.

1. Push the project to a **private** GitHub repository. `.env` is excluded from Git.
2. In Render, go to **New → Blueprint**, choose the repository and fill in the four secrets it asks for with the values from `.env`.
3. **Stop the local bot** before the one on Render starts: a token can only be used by one instance at a time.
4. In UptimeRobot, add an **HTTP(s)** monitor for `https://….onrender.com/`, every 5 or 10 minutes. Render puts a free service to sleep after 15 minutes without traffic.

The free plan includes 750 hours per month per workspace, enough for one service running all the time. Render can restart a free service at any moment; if that happens right when a report is due, that report may be missed.

## Tests

With the `venv` activated:

```bash
pip install -r requirements-dev.txt
python -m pytest
```

## Project structure

```text
bot.py               entry point, commands and buttons
config.py            reads and validates the .env variables
models.py            Pydantic schema and SQLAlchemy tables
db.py                saves and aggregates expenses
gemini_service.py    extracts data from text, voice and photos
charts.py            PNG charts
reports.py           report text and charts
scheduler.py         schedules the automatic reports
health.py            HTTP endpoint for Render / UptimeRobot
setup_supabase.py    connects .env to the Supabase project
render.yaml          Render configuration
tests/               unit tests
```

## Privacy

- Text messages, voice messages and receipt photos pass through Telegram and are sent to the **Gemini API (Google)** for analysis. On the free tier, Google may use the content to improve its products; see the [Gemini API terms](https://ai.google.dev/gemini-api/terms). Do not send photos or voice messages containing sensitive data.
- The bot does not store the audio of voice messages, only the extracted expense.
- Extracted expenses are stored in your database: locally with SQLite, or with the provider set in `DATABASE_URL`.
- The `.env` file contains secrets. It is excluded from Git and from the Docker image; do not share it.

## Troubleshooting

| Problem | Solution |
|---|---|
| `Conflict: terminated by other getUpdates request` | Two instances are using the same token. Stop one of them (for example, the local one or the one on Render). |
| The bot does not respond | Check `TELEGRAM_ALLOWED_USER_ID`: messages from other users are ignored silently. Then check the logs. |
| Automatic reports do not arrive | The bot must be running when the report is due, and the computer must not be asleep. Check `TIMEZONE` and that you pressed `/start`. For a missed report, use `/azi`, `/saptamana` or `/luna`. |
| `Lipsește variabila …` (missing variable) | Fill in the variable in `.env`, then restart the bot. |
| Gemini error | Check `GEMINI_API_KEY`, your account limits in AI Studio and the name in `GEMINI_MODEL`. |
| Receipt read incorrectly | Delete the entry and send a clearer photo with the total visible, or type the amount as text. |
| Amount misheard in a voice message | Delete the entry and send the voice message again, or type the expense as text. |
| Cannot connect to PostgreSQL | Check the URL-encoded password, the host and, on Supabase, that you are using Session pooler. |
