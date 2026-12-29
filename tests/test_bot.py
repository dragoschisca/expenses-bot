"""Update-uri reale trecute prin Application, cu un transport HTTP fals."""

import datetime as dt
import json
import logging
from html import unescape

import pytest
from telegram import Update
from telegram.request import BaseRequest

import bot
import reports
from config import ConfigError, Settings
from db import Database
from gemini_service import GeminiError, NotAnExpenseError, VoiceExpense
from models import Category, Currency, ExpenseData

OWNER = 42
STRANGER = 666
TODAY = dt.date(2026, 5, 13)
SENT_AT = dt.datetime(2026, 5, 12, 21, 30, tzinfo=dt.UTC)  # 13.05, 00:30 la Chișinău
ME = {"id": 1, "is_bot": True, "first_name": "B", "username": "b"}


class FakeTelegram(BaseRequest):
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.errors: dict[str, str] = {}

    read_timeout = 5

    async def initialize(self): ...

    async def shutdown(self): ...

    async def do_request(self, url, method, request_data=None, **_):
        if "/file/" in url:
            return 200, b"image-bytes"
        name = url.rsplit("/", 1)[1]
        params = request_data.parameters if request_data else {}
        if name == "getMe":
            return self._ok(ME)
        self.calls.append((name, params))
        if name in self.errors:
            error = {"ok": False, "error_code": 400, "description": self.errors[name]}
            return 400, json.dumps(error).encode()
        if name == "getFile":
            return self._ok(
                {"file_id": params["file_id"], "file_unique_id": "u", "file_path": "p/x"}
            )
        if name in ("sendMessage", "sendPhoto", "editMessageText"):
            return self._ok({"message_id": 500, "date": 0, "chat": chat(OWNER)})
        return self._ok(True)

    @staticmethod
    def _ok(result):
        return 200, json.dumps({"ok": True, "result": result}).encode()

    def named(self, name):
        return [params for called, params in self.calls if called == name]

    @property
    def last_text(self):
        return unescape(self.calls[-1][1]["text"]).replace("\u00a0", " ")


class FakeGemini:
    def __init__(self):
        self.calls = []
        self.closed = False
        self.transcript = "cafea <b> 45 & lei"
        self.result = ExpenseData(
            total_amount=45, currency=Currency.MDL, merchant="Tucano <&>",
            category=Category.DINING_DELIVERY, description="cafea <b>", date=TODAY,
        )  # fmt: skip

    async def _answer(self, *call):
        self.calls.append(call)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    async def parse_text(self, text, today):
        return await self._answer(text, today)

    async def parse_image(self, image, mime_type, today, caption=None):
        return await self._answer(image, mime_type, today, caption)

    async def parse_voice(self, audio, mime_type, today):
        return VoiceExpense(await self._answer(audio, mime_type, today), self.transcript)

    async def close(self):
        self.closed = True


def chat(user_id, kind="private"):
    return {"id": user_id if kind == "private" else -100, "type": kind, "title": "t"}


def voice(duration=5, **extra):
    return {
        "file_id": "v", "file_unique_id": "v", "duration": duration,
        "mime_type": "audio/ogg", "file_size": 1000, **extra,
    }  # fmt: skip


def user(user_id):
    return {"id": user_id, "is_bot": False, "first_name": "U"}


class Harness:
    def __init__(self, app, telegram, gemini, db):
        self.app, self.telegram, self.gemini, self.db = app, telegram, gemini, db

    async def send(self, *, by=OWNER, kind="private", field="message", **content):
        text = content.get("text", "")
        if text.startswith("/"):
            content["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text)}]
        message = {
            "message_id": 10, "date": int(SENT_AT.timestamp()),
            "chat": chat(by, kind), "from": user(by), **content,
        }  # fmt: skip
        await self.process({field: message})

    async def click(self, data, *, by=OWNER, kind="private", date=1):
        message = {"message_id": 11, "date": date, "chat": chat(by, kind)}
        query = {
            "id": "q", "from": user(by), "chat_instance": "c", "data": data, "message": message,
        }  # fmt: skip
        await self.process({"callback_query": query})

    async def process(self, payload):
        await self.app.process_update(
            Update.de_json({"update_id": 1, **payload}, self.app.bot)
        )

    def saved(self):
        return self.db.recent_expenses(OWNER)


@pytest.fixture
async def h(tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "today", lambda tz: TODAY)
    db = Database(f"sqlite:///{tmp_path}/t.db")
    db.init()
    gemini, telegram = FakeGemini(), FakeTelegram()
    settings = Settings(telegram_token="1:SECRET", allowed_user_id=OWNER, gemini_api_key="x")
    app = bot.build_application(settings, db, gemini)
    app.bot._request = (telegram, telegram)
    await app.initialize()
    yield Harness(app, telegram, gemini, db)
    await app.shutdown()
    db.close()


# --- Securitate ------------------------------------------------------------


@pytest.mark.parametrize(
    "sender",
    [{"by": STRANGER}, {"by": STRANGER, "kind": "group"}, {"by": OWNER, "kind": "group"}],
)
async def test_others_and_groups_are_silently_ignored(h, sender):
    expense = h.db.add_expense(OWNER, h.gemini.result)
    photo = [{"file_id": "f", "file_unique_id": "u", "width": 1, "height": 1}]
    for content in (
        {"text": "cafea 45"}, {"text": "/azi"}, {"text": "/start"}, {"photo": photo},
        {"voice": voice()},
    ):  # fmt: skip
        await h.send(**sender, **content)
    await h.click(f"del:{expense.id}", **sender)
    await h.click("junk", **sender)
    assert h.telegram.calls == []
    assert h.gemini.calls == []
    assert len(h.saved()) == 1


async def test_edited_message_is_not_saved_again(h):
    await h.send(field="edited_message", text="cafea 50")
    assert h.telegram.calls == [] and h.gemini.calls == []


# --- Înregistrare ----------------------------------------------------------


async def test_text_is_saved_and_confirmed(h):
    await h.send(text="cafea 45 lei")
    # Ziua trimiterii, în fusul configurat (UTC ar da 12 mai).
    assert h.gemini.calls == [("cafea 45 lei", TODAY)]
    [expense] = h.saved()
    assert [name for name, _ in h.telegram.calls] == ["sendChatAction", "sendMessage"]
    [reply] = h.telegram.named("sendMessage")
    assert "Tucano &lt;&amp;&gt;" in reply["text"] and "cafea &lt;b&gt;" in reply["text"]
    for part in ("45,00 MDL", "Restaurante & livrări", "13.05.2026"):
        assert part in h.telegram.last_text
    [[delete, change]] = reply["reply_markup"]["inline_keyboard"]
    assert (delete["text"], delete["callback_data"]) == ("🗑️ Șterge", f"del:{expense.id}")
    assert change["text"] == "✏️ Schimbă categoria"
    assert "Am auzit" not in reply["text"]


async def test_photo_uses_highest_resolution(h):
    sizes = [
        {"file_id": f"f{w}", "file_unique_id": f"u{w}", "width": w, "height": w}
        for w in (90, 1280, 320)
    ]
    await h.send(photo=sizes, caption="Linella")
    assert h.telegram.named("getFile") == [{"file_id": "f1280"}]
    assert h.gemini.calls == [(b"image-bytes", "image/jpeg", TODAY, "Linella")]
    assert len(h.saved()) == 1


def document(mime_type, size=1000):
    return {"file_id": "d", "file_unique_id": "d", "mime_type": mime_type, "file_size": size}


async def test_image_document(h):
    await h.send(document=document("image/png"))
    assert h.gemini.calls == [(b"image-bytes", "image/png", TODAY, None)]


@pytest.mark.parametrize(
    ("content", "answer"),
    [
        ({"document": document("image/png", 21 * 1024 * 1024)}, bot.TOO_LARGE),
        ({"document": document("image/gif")}, bot.UNSUPPORTED),
        ({"document": document("application/pdf")}, bot.UNSUPPORTED),
        ({"text": "/necunoscut"}, bot.UNSUPPORTED),
    ],
)
async def test_unsupported_content(h, content, answer):
    await h.send(**content)
    assert h.telegram.last_text == answer
    assert h.gemini.calls == [] and h.saved() == []


@pytest.mark.parametrize(
    ("error", "answer"),
    [
        (NotAnExpenseError("x"), bot.NOT_AN_EXPENSE),
        (GeminiError("x"), bot.GEMINI_FAILED),
        (RuntimeError("secret"), bot.UNEXPECTED),
    ],
)
async def test_errors_are_reported(h, error, answer):
    h.gemini.result = error
    await h.send(text="salut")
    assert h.telegram.last_text == answer
    assert h.telegram.calls[-1][1]["chat_id"] == OWNER
    assert h.saved() == []


async def test_voice_is_saved_and_confirmed(h):
    await h.send(voice=voice(mime_type="audio/mpeg"))
    assert h.telegram.named("getFile") == [{"file_id": "v"}]
    assert h.gemini.calls == [(b"image-bytes", "audio/mpeg", TODAY)]
    [expense] = h.saved()
    [reply] = h.telegram.named("sendMessage")
    assert reply["text"].splitlines()[-1] == "Am auzit: „cafea &lt;b&gt; 45 &amp; lei”"
    assert "45,00 MDL" in h.telegram.last_text
    [[delete, change]] = reply["reply_markup"]["inline_keyboard"]
    assert delete["callback_data"] == f"del:{expense.id}"
    assert change["callback_data"] == f"menu:{expense.id}"


async def test_long_transcript_is_shortened(h):
    h.gemini.transcript = "a" * 1000
    await h.send(voice=voice())
    assert h.telegram.last_text.splitlines()[-1] == f"Am auzit: „{'a' * 299}…”"


async def test_blank_transcript_is_omitted(h):
    h.gemini.transcript = " \n"
    await h.send(voice=voice())
    assert len(h.saved()) == 1
    assert "Am auzit" not in h.telegram.last_text


async def test_voice_of_exactly_the_limit_without_mime_type(h):
    content = voice(duration=60)
    del content["mime_type"]
    await h.send(voice=content)
    assert h.gemini.calls == [(b"image-bytes", "audio/ogg", TODAY)]
    assert len(h.saved()) == 1


@pytest.mark.parametrize(
    ("content", "answer"),
    [
        (voice(duration=61), bot.VOICE_TOO_LONG),
        (voice(file_size=bot.MAX_FILE_SIZE + 1), bot.VOICE_TOO_LARGE),
    ],
)
async def test_voice_over_the_limits_is_not_downloaded(h, content, answer):
    await h.send(voice=content)
    assert [name for name, _ in h.telegram.calls] == ["sendMessage"]
    assert h.telegram.last_text == answer
    assert h.gemini.calls == [] and h.saved() == []


@pytest.mark.parametrize(
    ("error", "answer"),
    [
        (
            NotAnExpenseError("x", transcript="salut <b> {0}"),
            bot.NOT_AN_EXPENSE_HEARD.format("salut &lt;b&gt; {0}"),
        ),
        (NotAnExpenseError("x", transcript=" "), bot.NOT_AN_EXPENSE),
        (NotAnExpenseError("x"), bot.NOT_AN_EXPENSE),
        (GeminiError("x"), bot.GEMINI_FAILED),
    ],
)
async def test_voice_errors_save_nothing(h, error, answer):
    h.gemini.result = error
    await h.send(voice=voice())
    assert h.telegram.calls[-1][1]["text"] == answer
    assert h.saved() == []


@pytest.mark.parametrize("kind", ["audio", "video_note"])
async def test_only_voice_notes_are_accepted(h, kind):
    await h.send(**{kind: voice(length=240)})
    assert h.telegram.last_text == bot.UNSUPPORTED
    assert h.gemini.calls == [] and h.saved() == []


async def test_polling_network_error_is_only_logged(h):
    await h.app.process_error(update=None, error=RuntimeError("rețea"))
    assert h.telegram.calls == []


# --- Butoane ---------------------------------------------------------------


@pytest.fixture
def expense(h):
    return h.db.add_expense(OWNER, h.gemini.result)


async def test_change_category(h, expense):
    await h.click(f"menu:{expense.id}")
    [menu] = h.telegram.named("editMessageText")
    buttons = [b for row in menu["reply_markup"]["inline_keyboard"] for b in row]
    assert len(buttons) == len(Category) + 1
    assert buttons[-1]["text"] == "⬅️ Înapoi"
    assert all(len(b["callback_data"].encode()) <= 64 for b in buttons)

    await h.click(f"set:{expense.id}:TRANSPORT")
    assert h.saved()[0].category == "TRANSPORT"
    assert "Transport" in h.telegram.last_text
    keyboard = h.telegram.calls[-1][1]["reply_markup"]["inline_keyboard"]
    assert keyboard[0][0]["callback_data"] == f"del:{expense.id}"


async def test_back_restores_main_keyboard(h, expense):
    await h.click(f"back:{expense.id}")
    keyboard = h.telegram.calls[-1][1]["reply_markup"]["inline_keyboard"]
    assert len(keyboard) == 1
    assert h.saved()[0].category == "DINING_DELIVERY"


async def test_delete_then_every_button_says_missing(h, expense):
    await h.click(f"del:{expense.id}")
    assert h.saved() == []
    assert "Șters" in h.telegram.last_text
    assert "reply_markup" not in h.telegram.calls[-1][1]
    for data in ("del:{}", "menu:{}", "set:{}:OTHER", "back:{}"):
        h.telegram.calls.clear()
        await h.click(data.format(expense.id))
        assert bot.MISSING in h.telegram.last_text


async def test_not_modified_is_ignored(h, expense):
    h.telegram.errors["editMessageText"] = "Bad Request: message is not modified"
    await h.click(f"back:{expense.id}")
    assert h.telegram.named("sendMessage") == []


async def test_stale_query_on_inaccessible_message_still_works(h, expense):
    h.telegram.errors["answerCallbackQuery"] = "Query is too old and response timeout expired"
    h.telegram.errors["editMessageText"] = "Message to edit not found"
    await h.click(f"set:{expense.id}:OTHER", date=0)  # date=0: InaccessibleMessage
    assert h.saved()[0].category == "OTHER"
    [message] = h.telegram.named("sendMessage")
    assert "Altele" in message["text"]


@pytest.mark.parametrize("data", ["junk", "set:1:NOPE", "del:x"])
async def test_unknown_callback_data(h, data):
    await h.click(data)
    assert [name for name, _ in h.telegram.calls] == ["answerCallbackQuery"]


# --- Comenzi ---------------------------------------------------------------


@pytest.mark.parametrize("command", ["/azi", "/saptamana", "/luna"])
async def test_report_commands(h, command):
    await h.send(text=command)
    assert "Nicio cheltuială" in h.telegram.last_text
    assert h.telegram.named("sendPhoto") == []

    h.db.add_expense(OWNER, h.gemini.result)
    h.telegram.calls.clear()
    await h.send(text=command)
    [(name, params)] = h.telegram.calls
    assert name == "sendPhoto"
    assert "45,00 MDL" in params["caption"].replace("\u00a0", " ")


async def test_history_shows_last_ten(h):
    await h.send(text="/istoric")
    assert "nicio cheltuială" in h.telegram.last_text
    for amount in range(1, 13):
        h.db.add_expense(OWNER, h.gemini.result.model_copy(update={"total_amount": amount}))
    await h.send(text="/istoric")
    lines = h.telegram.last_text.splitlines()[1:]
    assert len(lines) == 10
    assert "12,00 MDL" in lines[0]
    assert "Tucano &lt;&amp;&gt;" in h.telegram.calls[-1][1]["text"]


async def test_categories_and_help(h, expense):
    await h.send(text="/categorii")
    assert "Restaurante & livrări: 45,00 (100%)" in h.telegram.last_text
    await h.send(text="/start")
    assert "/saptamana" in h.telegram.last_text
    assert "mesaj vocal" in h.telegram.last_text


# --- Pornire și oprire -----------------------------------------------------


async def test_lifecycle_hooks(h):
    await h.app.post_init(h.app)
    [params] = h.telegram.named("setMyCommands")
    assert [c["command"] for c in params["commands"]][:3] == ["azi", "saptamana", "luna"]
    await h.app.post_shutdown(h.app)
    assert h.gemini.closed


def test_main_reports_config_error(monkeypatch):
    def fail():
        raise ConfigError("Lipsește variabila X")

    monkeypatch.setattr(bot, "load_settings", fail)
    with pytest.raises(SystemExit, match="Lipsește variabila X"):
        bot.main()


def test_logs_hide_the_token():
    formatter = bot._RedactingFormatter("1:SECRET")
    try:
        raise ValueError("token `1:SECRET` rejected")
    except ValueError as exc:
        info = (type(exc), exc, exc.__traceback__)
    record = logging.LogRecord("x", logging.ERROR, "", 0, "url/bot1:SECRET", None, info)
    assert "SECRET" not in formatter.format(record)
