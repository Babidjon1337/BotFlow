from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError, TelegramRetryAfter, TelegramServerError
from aiogram.methods import SendPhoto
from aiogram.types import BufferedInputFile, Message

from keyboard import main_kb
from services import main_get_started as help_card


def _msg(bot, with_photo=False, kind="private"):
    raw = {"message_id": 1, "date": 1700000000, "chat": {"id": 13, "type": kind}}
    if with_photo:
        raw["photo"] = [
            {"file_id": "thumb", "file_unique_id": "t", "width": 90, "height": 60},
            {"file_id": "large", "file_unique_id": "l", "width": 1500, "height": 1000},
        ]
    return Message.model_validate(raw, context={"bot": bot})


@pytest.fixture
def case(monkeypatch, tmp_path):
    monkeypatch.setenv("BOTFLOW_PRESENTATION_MODE", "widget")
    monkeypatch.setenv("BOTFLOW_HELP_WIDGET", "0")
    p = tmp_path / "guide.jpg"
    p.write_bytes(b"test photos are sent only to a fake transport")
    monkeypatch.setattr(help_card, "_IMAGE", p)
    monkeypatch.setattr(help_card, "_photo_cache", None)
    monkeypatch.setattr(main_kb, "WEBAPP_URL", "https://example.test/constructor")
    return Bot(token="1234567:offline", session=AsyncMock())


def _requests(bot):
    return [c.args[1] for c in bot.session.await_args_list]


def _check_action(request):
    rows = request.reply_markup.inline_keyboard
    assert len(rows) == len(rows[0]) == 1
    assert rows[0][0].text == "Открыть конструктор"
    assert rows[0][0].web_app.url == "https://example.test/constructor"
    assert request.parse_mode == "HTML"


@pytest.mark.anyio
async def test_single_captioned_photo_then_cached_file_id(case):
    case.session.return_value = _msg(case, with_photo=True)
    for _ in range(2):
        await help_card.send_get_started(_msg(case), main_bot_id=case.id)
    first, second = _requests(case)
    assert isinstance(first, SendPhoto) and isinstance(first.photo, BufferedInputFile)
    assert first.photo.data == help_card._IMAGE.read_bytes()
    assert isinstance(second, SendPhoto) and second.photo == "large"
    assert help_card._photo_cache == (case.id, "large")
    assert first.caption == second.caption == help_card.HELP_CAPTION
    assert len(first.caption) < 1024
    for marker in ("<b>1.", "<b>2.", "<b>3."):
        assert first.caption.count(marker) == 1
    for request in (first, second):
        _check_action(request)


@pytest.mark.anyio
async def test_wrong_owner_never_gets_cached_photo_and_nonprivate_does_not_send(case, monkeypatch):
    monkeypatch.setattr(help_card, "_photo_cache", (9999999, "foreign-id"))
    await help_card.send_get_started(_msg(case), main_bot_id=9999999)
    await help_card.send_get_started(_msg(case, kind="group"), main_bot_id=case.id)
    case.session.assert_not_awaited()
    await help_card.send_get_started(_msg(case), main_bot_id=case.id)
    assert isinstance(_requests(case)[0].photo, BufferedInputFile)


@pytest.mark.anyio
async def test_missing_asset_uses_single_text_even_if_cache_exists(case, monkeypatch, tmp_path):
    monkeypatch.setattr(help_card, "_IMAGE", tmp_path / "not-present.jpg")
    monkeypatch.setattr(help_card, "_photo_cache", (case.id, "old"))
    await help_card.send_get_started(_msg(case), main_bot_id=case.id)
    (request,) = _requests(case)
    assert request.__api_method__ == "sendMessage" and request.text == help_card.HELP_CAPTION
    _check_action(request)


@pytest.mark.anyio
async def test_explicit_rejection_sends_matching_text_no_second_photo(case, monkeypatch):
    monkeypatch.setattr(help_card, "_photo_cache", (case.id, "stale"))
    case.session.side_effect = [TelegramBadRequest(method=SendPhoto(chat_id=1, photo="x"), message="wrong file ID"), _msg(case)]
    await help_card.send_get_started(_msg(case), main_bot_id=case.id)
    photo, text = _requests(case)
    assert photo.photo == "stale" and text.text == photo.caption
    assert text.reply_markup == photo.reply_markup
    assert help_card._photo_cache is None


@pytest.mark.anyio
@pytest.mark.parametrize("error", [TimeoutError, TelegramNetworkError, TelegramServerError, TelegramForbiddenError, TelegramRetryAfter])
async def test_no_second_attempt_when_result_uncertain_or_blocked(case, error):
    args = {"method": SendPhoto(chat_id=1, photo="x"), "message":"fixture"}
    exc = error() if error is TimeoutError else error(**args, **({"retry_after": 5} if error is TelegramRetryAfter else {}))
    case.session.side_effect = exc
    await help_card.send_get_started(_msg(case), main_bot_id=case.id)
    case.session.assert_awaited_once()


def test_packaged_help_photo_decodes_and_fits_telegram_limits():
    from PIL import Image

    assert help_card._IMAGE.is_file()
    assert help_card._IMAGE.stat().st_size < 10 * 1024 * 1024
    with Image.open(help_card._IMAGE) as image:
        image.load()
        assert image.format == 'JPEG'
        width, height = image.size
        assert width + height <= 10000 and max(width, height) / min(width, height) <= 20


@pytest.mark.anyio
async def test_widget_renders_custom_svg_and_complete_caption(case, monkeypatch):
    import zlib
    monkeypatch.setenv("BOTFLOW_HELP_WIDGET", "1")
    await help_card.send_get_started(_msg(case), main_bot_id=case.id)
    (req,) = _requests(case)
    assert req.__api_method__ == "sendWidget"
    assert req.html == help_card._HTML.read_text()
    assert req.allow_queries is False
    assert req.html.count("<svg") >= 3 and "<script" not in req.html
    assert len(req.html.encode()) <= 32768 and len(zlib.compress(req.html.encode(), 9)) <= 4096
    assert not any(x in req.html for x in ("http:", "https:", "@import", "📲", "🧩", "🚀"))
    for step in ("1. Подключите бота.", "2. Соберите сценарий.", "3. Проверьте и запустите."):
        assert step in req.html
    assert req.caption == help_card.HELP_WIDGET_CAPTION
    assert len(req.caption) < 1024 and "<b>" not in req.caption
    assert all(term in req.caption for term in ("1.", "2.", "3.", "Telegram или MAX", "оплаты", "запустите"))
    buttons = req.reply_markup.inline_keyboard
    assert len(buttons) == len(buttons[0]) == 1
    assert buttons[0][0].web_app.url == "https://example.test/constructor"
    assert buttons[0][0].text == "Открыть конструктор"


@pytest.mark.anyio
async def test_explicit_widget_failure_falls_back_to_single_photo(case, monkeypatch):
    monkeypatch.setenv("BOTFLOW_HELP_WIDGET", "1")
    case.session.side_effect = [TelegramBadRequest(method=SendPhoto(chat_id=1, photo="x"), message="Rejected widget"), _msg(case, with_photo=True)]
    await help_card.send_get_started(_msg(case), main_bot_id=case.id)
    widget, photo = _requests(case)
    assert widget.__api_method__ == "sendWidget" and photo.__api_method__ == "sendPhoto"
    assert widget.reply_markup == photo.reply_markup
    assert photo.caption == help_card.HELP_CAPTION


@pytest.mark.parametrize("error", [TimeoutError, TelegramNetworkError, TelegramServerError, TelegramForbiddenError, TelegramRetryAfter])
@pytest.mark.anyio
async def test_help_widget_does_not_send_photo_after_ambiguous_result(case, monkeypatch, error):
    monkeypatch.setenv("BOTFLOW_HELP_WIDGET", "1")
    args = {"method": SendPhoto(chat_id=1, photo="x"), "message":"fixture"}
    case.session.side_effect = error() if error is TimeoutError else error(**args, **({"retry_after": 5} if error is TelegramRetryAfter else {}))
    await help_card.send_get_started(_msg(case), main_bot_id=case.id)
    case.session.assert_awaited_once()
    assert _requests(case)[0].__api_method__ == "sendWidget"


@pytest.mark.anyio
async def test_absent_widget_asset_skips_to_photo(case, monkeypatch, tmp_path):
    monkeypatch.setenv("BOTFLOW_HELP_WIDGET", "1")
    monkeypatch.setattr(help_card, "_HTML", tmp_path / "not-present.html")
    await help_card.send_get_started(_msg(case), main_bot_id=case.id)
    assert _requests(case)[0].__api_method__ == "sendPhoto"
    case.session.assert_awaited_once()
