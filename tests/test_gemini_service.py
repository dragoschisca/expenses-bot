import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from google.genai import errors

import gemini_service
from gemini_service import GeminiError, GeminiService, NotAnExpenseError, VoiceExpense
from models import Category, Currency

TODAY = date(2026, 3, 14)  # sâmbătă
API_KEY = "test-secret-key"


def reply(**overrides) -> str:
    return json.dumps(
        {
            "total_amount": 45,
            "currency": "MDL",
            "merchant": None,
            "category": "DINING_DELIVERY",
            "description": "Cafea",
            "date": "2026-03-14",
            "items": [],
        }
        | overrides
    )


@pytest.fixture
def client(monkeypatch):
    mock = MagicMock()
    mock.aio.models.generate_content = AsyncMock(return_value=SimpleNamespace(text=reply()))
    mock.aio.aclose = AsyncMock()
    mock.factory = MagicMock(return_value=mock)
    monkeypatch.setattr(gemini_service.genai, "Client", mock.factory)
    return mock


@pytest.fixture
def service(client):
    return GeminiService(API_KEY, "test-model", Currency.MDL)


def set_reply(client, text):
    client.aio.models.generate_content.return_value = SimpleNamespace(text=text)


def sent(client):
    return client.aio.models.generate_content.await_args.kwargs


async def test_parse_text(service, client):
    data = await service.parse_text("cafea 45 lei", TODAY)
    assert (data.total_amount, data.currency, data.category) == (
        45, Currency.MDL, Category.DINING_DELIVERY,
    )
    assert data.date == TODAY

    call = sent(client)
    assert call["model"] == "test-model"
    assert "cafea 45 lei" in call["contents"][0].parts[0].text
    config = call["config"]
    assert config.response_mime_type == "application/json"
    assert config.temperature <= 0.2
    assert "sâmbătă, 2026-03-14" in config.system_instruction
    assert "cafea 45 lei" not in config.system_instruction


@pytest.mark.parametrize(("caption", "expected"), [("cina cu Ana", "cina cu Ana"), (None, "bon")])
async def test_parse_image(service, client, caption, expected):
    set_reply(client, reply(items=[{"name": "Reducere", "price": -2}], date="2026-03-10"))
    data = await service.parse_image(b"jpeg", "image/jpeg", TODAY, caption)
    assert data.items[0].price == -2
    assert data.date == date(2026, 3, 10)

    image, text = sent(client)["contents"][0].parts
    assert (image.inline_data.data, image.inline_data.mime_type) == (b"jpeg", "image/jpeg")
    assert expected in text.text


async def test_sent_schema_allows_zero_and_uses_supported_keywords(service, client):
    await service.parse_text("cafea 45", TODAY)
    schema = sent(client)["config"].response_json_schema
    assert schema["properties"]["total_amount"] == {"type": "number", "minimum": 0}
    assert set(schema["required"]) == set(schema["properties"])
    assert schema["$defs"]["Currency"]["enum"] == list(Currency)
    assert schema["$defs"]["Category"]["enum"] == list(Category)
    dumped = json.dumps(schema)
    for unsupported in ("exclusiveMinimum", "exclusiveMaximum", "minLength", '"default"'):
        assert unsupported not in dumped


@pytest.mark.parametrize("total", [0, 0.0, 0.001])
async def test_zero_total_is_not_an_expense(service, client, total):
    set_reply(client, reply(total_amount=total, category="OTHER"))
    with pytest.raises(NotAnExpenseError):
        await service.parse_text("salut", TODAY)


async def test_blank_text_skips_api(service, client):
    with pytest.raises(NotAnExpenseError):
        await service.parse_text("  ", TODAY)
    client.aio.models.generate_content.assert_not_awaited()


async def test_future_date_becomes_today(service, client):
    set_reply(client, reply(date="2026-12-03"))
    assert (await service.parse_text("cafea 45", TODAY)).date == TODAY


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "SENSITIVE not json",
        '{"total_amount": 45, "merchant": "SENSITIVE',
        "[]",
        "null",
        reply(currency="SENSITIVE"),
        reply(total_amount=-5),
        reply(total_amount=None),
        reply(total_amount=float("nan")),
        reply(date="SENSITIVE"),
        reply(extra="SENSITIVE"),
    ],
)
async def test_bad_output_is_gemini_error(service, client, caplog, raw):
    set_reply(client, raw)
    with pytest.raises(GeminiError) as exc:
        await service.parse_text("cafea 45", TODAY)
    assert not isinstance(exc.value, NotAnExpenseError)
    assert "SENSITIVE" not in str(exc.value) + caplog.text


@pytest.mark.parametrize(
    "error",
    [
        errors.ClientError(400, {"error": {"message": f"bad key {API_KEY}", "status": "X"}}),
        errors.ServerError(503, {"error": {"message": API_KEY, "status": "UNAVAILABLE"}}),
        errors.UnknownApiResponseError(f"Raw response: {API_KEY}"),
        httpx.ConnectError(API_KEY),
        httpx.ReadTimeout(API_KEY),
        TimeoutError(API_KEY),
    ],
)
async def test_api_failures_do_not_leak(service, client, caplog, error):
    client.aio.models.generate_content.side_effect = error
    with pytest.raises(GeminiError) as exc:
        await service.parse_text("cafea 45", TODAY)
    assert not isinstance(exc.value, NotAnExpenseError)
    assert exc.value.__suppress_context__
    assert API_KEY not in str(exc.value) + caplog.text


async def test_parse_voice(service, client):
    set_reply(client, reply(transcript=" cafea patruzeci și cinci de lei "))
    result = await service.parse_voice(b"OggS", "audio/ogg", TODAY)
    assert isinstance(result, VoiceExpense)
    assert result.transcript == "cafea patruzeci și cinci de lei"
    assert (result.data.total_amount, result.data.currency) == (45, Currency.MDL)

    call = sent(client)
    audio = call["contents"][0].parts[0].inline_data
    assert (audio.data, audio.mime_type) == (b"OggS", "audio/ogg")
    config = call["config"]
    base_prompt = gemini_service._build_prompt(TODAY, Currency.MDL)
    assert config.system_instruction == base_prompt + gemini_service._VOICE_PROMPT
    schema = config.response_json_schema
    assert schema["properties"]["transcript"] == {"type": "string"}
    assert set(schema["required"]) == set(schema["properties"])


async def test_voice_does_not_change_text_and_image_requests(service, client):
    set_reply(client, reply(transcript="cafea"))
    await service.parse_voice(b"OggS", "audio/ogg", TODAY)
    set_reply(client, reply())
    for request in (
        service.parse_text("cafea 45", TODAY),
        service.parse_image(b"jpeg", "image/jpeg", TODAY),
    ):
        await request
        config = sent(client)["config"]
        assert config.response_json_schema == gemini_service._response_schema()
        assert "transcript" not in config.response_json_schema["properties"]
        assert config.system_instruction == gemini_service._build_prompt(TODAY, Currency.MDL)


@pytest.mark.parametrize(
    ("transcript", "expected"), [("am luat o cafea", "am luat o cafea"), (" ", None), (7, None)]
)
async def test_voice_zero_total_carries_transcript(service, client, caplog, transcript, expected):
    set_reply(client, reply(total_amount=0, transcript=transcript))
    with pytest.raises(NotAnExpenseError) as exc:
        await service.parse_voice(b"OggS", "audio/ogg", TODAY)
    assert exc.value.transcript == expected
    assert "am luat" not in str(exc.value) + caplog.text


@pytest.mark.parametrize("extra", [{}, {"transcript": None}, {"transcript": ["cafea"]}])
async def test_voice_without_valid_transcript_keeps_expense(service, client, extra):
    set_reply(client, reply(**extra))
    result = await service.parse_voice(b"OggS", "audio/ogg", TODAY)
    assert (result.data.total_amount, result.transcript) == (45, "")


@pytest.mark.parametrize(
    "raw",
    [
        None,
        '{"transcript": "SENSITIVE',
        "[]",
        reply(transcript="SENSITIVE", currency="XYZ"),
        reply(transcript="SENSITIVE", total_amount=None),
    ],
)
async def test_voice_bad_output_is_gemini_error(service, client, caplog, raw):
    set_reply(client, raw)
    with pytest.raises(GeminiError) as exc:
        await service.parse_voice(b"OggS", "audio/ogg", TODAY)
    assert not isinstance(exc.value, NotAnExpenseError)
    assert "SENSITIVE" not in str(exc.value) + caplog.text


async def test_voice_api_error(service, client, caplog):
    client.aio.models.generate_content.side_effect = errors.ServerError(
        503, {"error": {"message": API_KEY, "status": "UNAVAILABLE"}}
    )
    with pytest.raises(GeminiError) as exc:
        await service.parse_voice(b"OggS", "audio/ogg", TODAY)
    assert not isinstance(exc.value, NotAnExpenseError)
    assert API_KEY not in str(exc.value) + caplog.text


async def test_empty_voice_skips_api(service, client):
    with pytest.raises(NotAnExpenseError) as exc:
        await service.parse_voice(b"", "audio/ogg", TODAY)
    assert exc.value.transcript is None
    client.aio.models.generate_content.assert_not_awaited()


async def test_voice_future_date_becomes_today(service, client):
    set_reply(client, reply(date="2026-12-03", transcript="cafea 45"))
    result = await service.parse_voice(b"OggS", "audio/ogg", TODAY)
    assert result.data.date == TODAY


async def test_client_options_and_close(service, client):
    options = client.factory.call_args.kwargs["http_options"]
    assert options.timeout == gemini_service.REQUEST_TIMEOUT_MS
    assert options.retry_options.attempts == gemini_service.RETRY_ATTEMPTS
    await service.close()
    client.aio.aclose.assert_awaited_once()
    client.close.assert_called_once()


@pytest.mark.parametrize(
    ("default", "lei"), [("MDL", "MDL"), ("RON", "RON"), ("EUR", "MDL"), ("USD", "MDL")]
)
def test_prompt_currency(default, lei):
    prompt = gemini_service._build_prompt(TODAY, Currency(default))
    assert f"lipsește, folosește {default}" in prompt
    assert f"înseamnă {lei}" in prompt.replace("\n", " ")
