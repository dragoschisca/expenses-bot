"""Botul Telegram: handlere, securitate și pornire (`python bot.py`)."""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Awaitable, Callable
from contextlib import suppress

from telegram import (
    BotCommand,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    ReplyParameters,
    Update,
)
from telegram.constants import ChatAction, ChatType, FileSizeLimit, ParseMode
from telegram.error import BadRequest, InvalidToken, TelegramError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    TypeHandler,
    filters,
)

import reports
from charts import format_amount
from config import ConfigError, Settings, load_settings
from db import Database
from gemini_service import GeminiError, GeminiService, NotAnExpenseError, VoiceExpense
from health import start_health_server
from models import CATEGORY_EMOJI, CATEGORY_LABELS, Category, Expense, ExpenseData
from scheduler import schedule_reports

logger = logging.getLogger(__name__)

Context = ContextTypes.DEFAULT_TYPE

MAX_FILE_SIZE = int(FileSizeLimit.FILESIZE_DOWNLOAD)  # 20 MB, limita Bot API
MAX_VOICE_SECONDS = 60
IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/heic", "image/heif"}

COMMANDS = [
    BotCommand("azi", "Cheltuielile de azi"),
    BotCommand("saptamana", "Cheltuielile săptămânii"),
    BotCommand("luna", "Cheltuielile lunii"),
    BotCommand("istoric", "Ultimele 10 cheltuieli"),
    BotCommand("categorii", "Categoriile din luna curentă"),
    BotCommand("help", "Ajutor"),
]

HELP = (
    "👋 Trimite-mi o <b>poză cu bonul</b>, un <b>mesaj vocal</b> (cel mult "
    f"{MAX_VOICE_SECONDS} de secunde) sau un text scurt, de exemplu:\n"
    "• cafea 45 lei\n• glovo sushi 320 mdl\n• abonament sală 600\n\n"
    + "\n".join(f"/{c.command} – {c.description}" for c in COMMANDS)
)
NOT_AN_EXPENSE = (
    "🤔 Nu am găsit o cheltuială aici. Scrie ce ai cumpărat și suma "
    "(ex: „cafea 45 lei”) sau trimite o poză mai clară, cu totalul vizibil."
)
NOT_AN_EXPENSE_HEARD = (
    "🤔 Am auzit: „{}”, dar nu am găsit o cheltuială cu sumă. "
    "Repetă mesajul și spune ce ai cumpărat și suma."
)
GEMINI_FAILED = (
    "⚠️ Nu am putut analiza mesajul acum, deci nu am salvat nimic. "
    "Încearcă din nou în câteva momente."
)
UNSUPPORTED = (
    "Pot procesa doar text, mesaje vocale și imagini (JPG, PNG, WEBP, HEIC). Vezi /help."
)
TOO_LARGE = "Imaginea depășește 20 MB. Trimite-o ca poză sau micșoreaz-o."
VOICE_TOO_LONG = (
    f"Mesajul vocal depășește {MAX_VOICE_SECONDS} de secunde. Trimite unul mai scurt, "
    "cu o singură cheltuială."
)
VOICE_TOO_LARGE = "Mesajul vocal depășește 20 MB. Trimite unul mai scurt."
MISSING = "Cheltuiala nu mai există."
UNEXPECTED = "⚠️ A apărut o eroare. Verifică /istoric înainte să încerci din nou."


# --- Texte și tastaturi ----------------------------------------------------


def _expense_text(expense: Expense, title: str = "✅ Salvat") -> str:
    amount = f"{format_amount(expense.total_amount)} {expense.currency}"
    lines = [
        f"{title}: <b>{amount}</b>",
        f"Categorie: {reports.category_name(Category(expense.category))}",
    ]
    if expense.merchant:
        lines.append(f"Magazin: {reports.safe(expense.merchant, 100)}")
    if expense.description:
        lines.append(f"Descriere: {reports.safe(expense.description, 300)}")
    lines.append(f"Data: {reports.format_date(expense.date)}")
    return "\n".join(lines)


def _transcript(text: str | None) -> str:
    return reports.safe(text or "", 300)


def _history_line(expense: Expense) -> str:
    label = reports.safe(expense.merchant or expense.description or "–", 60)
    return (
        f"{expense.date:%d.%m} {CATEGORY_EMOJI[Category(expense.category)]} "
        f"<b>{format_amount(expense.total_amount)} {expense.currency}</b> · {label}"
    )


def _main_keyboard(expense_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🗑️ Șterge", callback_data=f"del:{expense_id}"),
                InlineKeyboardButton(
                    "✏️ Schimbă categoria", callback_data=f"menu:{expense_id}"
                ),
            ]
        ]
    )


def _category_keyboard(expense_id: int) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(
            f"{CATEGORY_EMOJI[c]} {CATEGORY_LABELS[c]}",
            callback_data=f"set:{expense_id}:{c}",
        )
        for c in Category
    ]
    rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    rows.append([InlineKeyboardButton("⬅️ Înapoi", callback_data=f"back:{expense_id}")])
    return InlineKeyboardMarkup(rows)


# --- Aplicația --------------------------------------------------------------


def build_application(settings: Settings, db: Database, gemini: GeminiService) -> Application:
    user_id = settings.allowed_user_id

    async def gate(update: Update, _: Context) -> None:
        """Singura poartă de acces: rulează înaintea tuturor handlerelor.

        Trec doar mesajele noi și butoanele proprietarului, în chat privat. Mesajele
        editate se opresc aici, altfel ar salva cheltuiala a doua oară.
        """
        user, chat = update.effective_user, update.effective_chat
        allowed = (
            (update.message or update.callback_query)
            and user
            and user.id == user_id
            and chat
            and chat.type == ChatType.PRIVATE
        )
        if not allowed:
            raise ApplicationHandlerStop

    async def show_help(update: Update, _: Context) -> None:
        await update.message.reply_html(HELP)

    def report_command(build, empty: str):
        async def handler(update: Update, context: Context) -> None:
            day = reports.today(settings.timezone)
            built = await asyncio.to_thread(build, db, user_id, day)
            if not built:
                await update.message.reply_text(empty)
            await reports.send_reports(context.bot, update.effective_chat.id, built)

        return handler

    async def show_history(update: Update, _: Context) -> None:
        expenses = await asyncio.to_thread(db.recent_expenses, user_id, 10)
        if not expenses:
            await update.message.reply_text("Nu ai nicio cheltuială înregistrată.")
            return
        lines = [_history_line(e) for e in expenses]
        await update.message.reply_html("\n".join(["<b>🕘 Ultimele cheltuieli</b>", *lines]))

    async def show_categories(update: Update, _: Context) -> None:
        day = reports.today(settings.timezone)
        text = await asyncio.to_thread(reports.categories_text, db, user_id, day)
        await update.message.reply_html(text or "Nicio cheltuială luna aceasta.")

    async def record(
        message: Message, parse: Callable[[], Awaitable[ExpenseData | VoiceExpense]]
    ) -> None:
        with suppress(TelegramError):
            await message.reply_chat_action(ChatAction.TYPING)
        try:
            parsed = await parse()
        except NotAnExpenseError as exc:
            heard = _transcript(exc.transcript)
            await message.reply_html(
                NOT_AN_EXPENSE_HEARD.format(heard) if heard else NOT_AN_EXPENSE
            )
            return
        except GeminiError:
            logger.exception("Gemini nu a putut procesa mesajul")
            await message.reply_text(GEMINI_FAILED)
            return
        if isinstance(parsed, VoiceExpense):
            data, heard = parsed.data, _transcript(parsed.transcript)
        else:
            data, heard = parsed, ""
        expense = await asyncio.to_thread(db.add_expense, user_id, data)
        text = _expense_text(expense)
        if heard:
            text += f"\nAm auzit: „{heard}”"
        await message.reply_html(
            text,
            reply_markup=_main_keyboard(expense.id),
            # Cheltuiala e deja salvată: confirmarea pleacă și dacă originalul a fost șters.
            reply_parameters=ReplyParameters(
                message.message_id, allow_sending_without_reply=True
            ),
        )

    def sent_on(message: Message):
        """Ziua trimiterii: corectă și pentru mesajele primite cât botul era oprit."""
        return message.date.astimezone(settings.timezone).date()

    async def on_text(update: Update, _: Context) -> None:
        message = update.message
        await record(message, lambda: gemini.parse_text(message.text, sent_on(message)))

    async def on_image(update: Update, _: Context) -> None:
        message = update.message
        if message.photo:
            image, mime_type = max(message.photo, key=lambda p: p.width * p.height), "image/jpeg"
        else:
            image, mime_type = message.document, message.document.mime_type
        if mime_type not in IMAGE_TYPES:
            await message.reply_text(UNSUPPORTED)
            return
        if (image.file_size or 0) > MAX_FILE_SIZE:
            await message.reply_text(TOO_LARGE)
            return

        async def parse() -> ExpenseData:
            content = bytes(await (await image.get_file()).download_as_bytearray())
            return await gemini.parse_image(
                content, mime_type, sent_on(message), message.caption
            )

        await record(message, parse)

    async def on_voice(update: Update, _: Context) -> None:
        message = update.message
        voice = message.voice
        if voice.duration > MAX_VOICE_SECONDS:
            await message.reply_text(VOICE_TOO_LONG)
            return
        if (voice.file_size or 0) > MAX_FILE_SIZE:
            await message.reply_text(VOICE_TOO_LARGE)
            return

        async def parse() -> VoiceExpense:
            content = bytes(await (await voice.get_file()).download_as_bytearray())
            return await gemini.parse_voice(
                content, voice.mime_type or "audio/ogg", sent_on(message)
            )

        await record(message, parse)

    async def on_other(update: Update, _: Context) -> None:
        await update.message.reply_text(UNSUPPORTED)

    async def edit(
        query: CallbackQuery, context: Context, text: str, keyboard: InlineKeyboardMarkup | None
    ) -> None:
        # Prin bot, nu prin query.message, care poate fi InaccessibleMessage.
        chat_id, message_id = query.message.chat.id, query.message.message_id
        try:
            await context.bot.edit_message_text(
                text, chat_id, message_id, parse_mode=ParseMode.HTML, reply_markup=keyboard
            )
        except BadRequest as exc:
            if "not modified" in exc.message.lower():  # dublu-click
                return
            logger.warning("Mesajul nu poate fi editat (%s); trimit altul", exc.message)
            await context.bot.send_message(
                chat_id, text, parse_mode=ParseMode.HTML, reply_markup=keyboard
            )

    async def on_button(update: Update, context: Context) -> None:
        query = update.callback_query
        action, expense_id, category = context.match.groups()
        expense_id = int(expense_id)

        if action == "set":
            expense = await asyncio.to_thread(
                db.update_category, user_id, expense_id, Category(category)
            )
        else:
            expense = await asyncio.to_thread(db.get_expense, user_id, expense_id)
        if expense and action == "del":
            if not await asyncio.to_thread(db.delete_expense, user_id, expense_id):
                expense = None

        # Telegram refuză răspunsul la butoane apăsate cu mult timp în urmă (bot oprit).
        with suppress(BadRequest):
            await query.answer(None if expense else MISSING)

        if expense is None:
            await edit(query, context, f"🗑️ {MISSING}", None)
        elif action == "del":
            await edit(query, context, _expense_text(expense, "🗑️ Șters"), None)
        elif action == "menu":
            await edit(query, context, _expense_text(expense), _category_keyboard(expense_id))
        else:
            await edit(query, context, _expense_text(expense), _main_keyboard(expense_id))

    async def on_unknown_button(update: Update, _: Context) -> None:
        with suppress(BadRequest):
            await update.callback_query.answer("Buton expirat.")

    async def on_error(update: object, context: Context) -> None:
        logger.error("Eroare neașteptată", exc_info=context.error)
        # Fără update și job, eroarea vine din polling (rețea): se reia singur.
        if isinstance(update, Update) or context.job:
            with suppress(TelegramError):
                await context.bot.send_message(user_id, UNEXPECTED)

    health_server: asyncio.Server | None = None

    async def post_init(app: Application) -> None:
        nonlocal health_server
        if settings.port:
            health_server = await start_health_server(
                settings.port, lambda: app.updater.running
            )
        try:
            await app.bot.set_my_commands(COMMANDS)
        except TelegramError as exc:
            logger.warning("Nu am putut seta meniul de comenzi: %s", exc)

    async def post_shutdown(_: Application) -> None:
        if health_server:
            health_server.close()
        try:
            await gemini.close()
        finally:
            await asyncio.to_thread(db.close)

    app = (
        ApplicationBuilder()
        .token(settings.telegram_token)
        .connect_timeout(15)
        .read_timeout(30)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    app.add_handler(TypeHandler(Update, gate), group=-1)

    app.add_handler(CommandHandler(["start", "help"], show_help))
    app.add_handler(
        CommandHandler("azi", report_command(reports.build_daily, "Nicio cheltuială azi. 🎉"))
    )
    app.add_handler(
        CommandHandler(
            "saptamana",
            report_command(
                reports.build_weekly, "Nicio cheltuială săptămâna aceasta sau trecută."
            ),
        )
    )
    app.add_handler(
        CommandHandler(
            "luna", report_command(reports.build_monthly, "Nicio cheltuială luna aceasta.")
        )
    )
    app.add_handler(CommandHandler("istoric", show_history))
    app.add_handler(CommandHandler("categorii", show_categories))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.IMAGE, on_image))
    app.add_handler(MessageHandler(filters.VOICE, on_voice))
    app.add_handler(MessageHandler(~filters.StatusUpdate.ALL, on_other))
    app.add_handler(
        CallbackQueryHandler(
            on_button,
            pattern=rf"^(set|del|menu|back):(\d+)(?::({'|'.join(Category)}))?$",
        )
    )
    app.add_handler(CallbackQueryHandler(on_unknown_button))
    app.add_error_handler(on_error)

    schedule_reports(app, settings, db)
    return app


class _RedactingFormatter(logging.Formatter):
    """Ascunde token-ul: PTB îl scrie în log dacă Telegram îl respinge."""

    def __init__(self, secret: str) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self._secret = secret

    def format(self, record: logging.LogRecord) -> str:
        return super().format(record).replace(self._secret, "<token>")


def _setup_logging(token: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(_RedactingFormatter(token))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    # httpx scrie la INFO fiecare URL, iar URL-urile Bot API conțin token-ul.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)


def main() -> None:
    try:
        settings = load_settings()
    except ConfigError as exc:
        sys.exit(f"Configurare invalidă: {exc}")

    _setup_logging(settings.telegram_token)
    db = Database(settings.database_url)
    db.init()
    gemini = GeminiService(
        settings.gemini_api_key, settings.gemini_model, settings.default_currency
    )
    app = build_application(settings, db, gemini)
    try:
        app.run_polling(
            allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY],
            bootstrap_retries=-1,
            timeout=50,  # long polling: mai puține cereri când nu se întâmplă nimic
        )
    except InvalidToken:
        sys.exit("TELEGRAM_BOT_TOKEN a fost respins de Telegram. Verifică-l la @BotFather.")


if __name__ == "__main__":
    main()
