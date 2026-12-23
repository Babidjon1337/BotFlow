from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendMessage, SendPhoto
from aiogram.types import FSInputFile, Message

from handlers import main_bot
from keyboard import main_kb


@pytest.fixture(autouse=True)
def check_classic_welcome(monkeypatch):
    monkeypatch.setenv("BOTFLOW_PRESENTATION_MODE", "widget")
    monkeypatch.setenv("BOTFLOW_START_WIDGET", "0")


@pytest.mark.anyio
async def test_first_and_returning_start_offer_direct_botflow_and_truthful_help(monkeypatch, tmp_path):
    monkeypatch.setattr(main_bot, "_WELCOME_IMAGE", tmp_path / "missing.jpg")
    create = AsyncMock()
    monkeypatch.setattr(main_bot, "create_user_if_not_exists", create)
    monkeypatch.setattr(main_bot, "get_user_by_tg_id", AsyncMock(side_effect=[None, SimpleNamespace(id=1)]))
    monkeypatch.setattr(main_kb, "WEBAPP_URL", "https://example.test/botflow")
    message = SimpleNamespace(
        bot=SimpleNamespace(id=main_bot.MAIN_BOT_TG_ID),
        from_user=SimpleNamespace(id=42), answer=AsyncMock(),
    )

    await main_bot.start_command_handler(message)
    first = message.answer.await_args
    texts = [button.text for row in first.kwargs["reply_markup"].inline_keyboard for button in row]
    assert texts == ["Открыть конструктор", "Как начать"]
    assert "Telegram или MAX" in first.args[0]
    assert "настройте приём оплаты" in first.args[0]
    assert "Бот для продаж" in first.args[0]
    assert "черновик" in first.args[0]
    assert "видео" not in first.args[0]
    assert first.kwargs["reply_markup"].inline_keyboard[0][0].web_app.url.startswith("https://")
    create.assert_awaited_once_with(42)

    await main_bot.start_command_handler(message)
    returning = message.answer.await_args
    assert "Ваш рабочий кабинет" in returning.args[0]
    assert "Создайте нового бота" in returning.args[0]
    assert [b.text for row in returning.kwargs["reply_markup"].inline_keyboard for b in row] == [
        "Открыть конструктор", "Как начать",
    ]
    create.assert_awaited_once()


@pytest.mark.anyio
async def test_existing_help_callback_offers_real_setup_without_video_promise(monkeypatch, tmp_path):
    from services import main_get_started
    monkeypatch.setattr(main_get_started, "_IMAGE", tmp_path / "unavailable.jpg")
    monkeypatch.setenv("BOTFLOW_HELP_WIDGET", "0")
    monkeypatch.setattr(main_kb, "WEBAPP_URL", "https://example.test/botflow")
    bot = Bot(token=f"{main_bot.MAIN_BOT_TG_ID}:offline", session=AsyncMock())
    callback = SimpleNamespace(message=_start(bot, 42), answer=AsyncMock())
    await main_bot.main_video_learning_handler(callback)
    callback.answer.assert_awaited_once()
    bot.session.assert_awaited_once()
    method = bot.session.await_args.args[1]
    assert method.__api_method__ == "sendMessage"
    assert "Telegram или MAX" in method.text and "сценарий" in method.text
    assert "видео" not in method.text
    assert method.reply_markup.inline_keyboard[0][0].web_app.url == "https://example.test/botflow"


@pytest.mark.anyio
async def test_gift_deep_link_is_not_replaced_by_welcome(monkeypatch):
    from database.requests import access_link_rq

    redeem = AsyncMock(return_value=(True, "Подарок активирован."))
    monkeypatch.setattr(access_link_rq, "redeem_access_link", redeem)
    monkeypatch.setattr(main_bot, "create_user_if_not_exists", AsyncMock())
    message = SimpleNamespace(
        bot=SimpleNamespace(id=main_bot.MAIN_BOT_TG_ID),
        from_user=SimpleNamespace(id=42), answer=AsyncMock(),
    )

    await main_bot.start_command_handler(message, SimpleNamespace(args="gl_example"))

    redeem.assert_awaited_once_with("example", 42)
    message.answer.assert_awaited_once_with("Подарок активирован.", parse_mode="HTML")


@pytest.fixture
def welcome_bot(monkeypatch, tmp_path):
    from services import main_start_promo
    monkeypatch.setattr(main_start_promo, "_VIDEO", tmp_path / "no-promo.mp4")
    image = tmp_path / "botflow-start.jpg"
    image.write_bytes(b"fixture-only")
    monkeypatch.setattr(main_bot, "_WELCOME_IMAGE", image)
    monkeypatch.setattr(main_bot, "_welcome_file_id", None)
    monkeypatch.setattr(main_bot, "create_user_if_not_exists", AsyncMock())
    monkeypatch.setattr(main_bot, "get_user_by_tg_id", AsyncMock(return_value=None))
    monkeypatch.setattr(main_kb, "WEBAPP_URL", "https://example.test/botflow")
    return Bot(token=f"{main_bot.MAIN_BOT_TG_ID}:offline", session=AsyncMock())


def _start(bot, uid):
    return Message.model_validate({
        "message_id": uid, "date": 1700000000, "chat": {"id": uid, "type": "private"},
        "from": {"id": uid, "first_name": "Test", "is_bot": False}, "text": "/start",
    }, context={"bot": bot})


def _photo(file_id):
    return SimpleNamespace(photo=[SimpleNamespace(file_id="thumb"), SimpleNamespace(file_id=file_id)])


@pytest.mark.anyio
async def test_first_owner_photo_upload_cached_across_owners_not_shown_on_repeat(welcome_bot):
    bot = welcome_bot
    bot.session.side_effect = [_photo("large"), _photo("large"), None]
    await main_bot.start_command_handler(_start(bot, 1))
    await main_bot.start_command_handler(_start(bot, 2))
    main_bot.get_user_by_tg_id.return_value = SimpleNamespace(id=1)
    await main_bot.start_command_handler(_start(bot, 1))
    upload, cached, repeat = [call.args[1] for call in bot.session.await_args_list]
    assert isinstance(upload, SendPhoto) and isinstance(upload.photo, FSInputFile)
    assert upload.photo.path == main_bot._WELCOME_IMAGE
    assert isinstance(cached, SendPhoto) and cached.photo == "large"
    assert 0 < len(upload.caption) <= 1024 and upload.caption == cached.caption
    assert upload.reply_markup == cached.reply_markup
    assert upload.reply_markup.inline_keyboard[0][0].text == "Открыть конструктор"
    assert isinstance(repeat, SendMessage) and "Ваш рабочий кабинет" in repeat.text
    assert main_bot.create_user_if_not_exists.await_count == 2


@pytest.mark.anyio
async def test_rejected_cached_image_is_reuploaded_once(welcome_bot, monkeypatch):
    bot = welcome_bot
    monkeypatch.setattr(main_bot, "_welcome_file_id", "expired")
    bot.session.side_effect = [
        TelegramBadRequest(method=SendPhoto(chat_id=1, photo="expired"), message="wrong file_id"),
        _photo("fresh"),
    ]
    await main_bot.start_command_handler(_start(bot, 1))
    rejected, uploaded = [call.args[1] for call in bot.session.await_args_list]
    assert rejected.photo == "expired" and isinstance(uploaded.photo, FSInputFile)
    assert main_bot._welcome_file_id == "fresh"


@pytest.mark.anyio
@pytest.mark.parametrize("failure", [
    TelegramBadRequest(method=SendPhoto(chat_id=1, photo="x"), message="invalid photo"),
])
async def test_failed_image_falls_back_to_same_welcome_and_button(welcome_bot, failure):
    bot = welcome_bot
    bot.session.side_effect = [failure, None]
    await main_bot.start_command_handler(_start(bot, 1))
    upload, fallback = [call.args[1] for call in bot.session.await_args_list]
    assert isinstance(upload, SendPhoto) and isinstance(fallback, SendMessage)
    assert upload.caption == fallback.text and upload.reply_markup == fallback.reply_markup
    assert upload.parse_mode == fallback.parse_mode == "HTML"
    assert main_bot._welcome_file_id is None


@pytest.mark.anyio
async def test_main_photo_cache_cannot_be_used_by_another_bot(welcome_bot, monkeypatch):
    monkeypatch.setattr(main_bot, "_welcome_file_id", "main-only")
    other = Bot(token=f"{welcome_bot.id + 1}:offline", session=AsyncMock())
    await main_bot.start_command_handler(_start(other, 1))
    other.session.assert_awaited_once()
    assert isinstance(other.session.await_args.args[1], SendMessage)
    assert main_bot._welcome_file_id == "main-only"
