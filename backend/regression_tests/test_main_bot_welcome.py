from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from handlers import main_bot
from keyboard import main_kb


@pytest.mark.anyio
async def test_first_and_returning_start_offer_direct_botflow_and_truthful_help(monkeypatch):
    create = AsyncMock()
    monkeypatch.setattr(main_bot, "create_user_if_not_exists", create)
    monkeypatch.setattr(main_bot, "get_user_by_tg_id", AsyncMock(side_effect=[None, SimpleNamespace(id=1)]))
    monkeypatch.setattr(main_kb, "WEBAPP_URL", "https://example.test/botflow")
    message = SimpleNamespace(from_user=SimpleNamespace(id=42), answer=AsyncMock())

    await main_bot.start_command_handler(message)
    first = message.answer.await_args
    texts = [button.text for row in first.kwargs["reply_markup"].inline_keyboard for button in row]
    assert texts == ["Открыть BotFlow"]
    assert "Telegram или MAX" in first.args[0]
    assert "через менеджера или с онлайн-оплатой" in first.args[0]
    assert "1. Подключите" in first.args[0]
    assert "2. Настройте" in first.args[0]
    assert "3. Проверьте" in first.args[0]
    assert "черновик" in first.args[0]
    assert "видео" not in first.args[0]
    assert first.kwargs["reply_markup"].inline_keyboard[0][0].web_app.url.startswith("https://")
    create.assert_awaited_once_with(42)

    await main_bot.start_command_handler(message)
    returning = message.answer.await_args
    assert "Откройте своих ботов" in returning.args[0]
    assert len(returning.args[0]) < len(first.args[0])
    assert [b.text for row in returning.kwargs["reply_markup"].inline_keyboard for b in row] == [
        "Открыть BotFlow", "Как начать",
    ]
    create.assert_awaited_once()


@pytest.mark.anyio
async def test_existing_help_callback_offers_real_setup_without_video_promise(monkeypatch):
    monkeypatch.setattr(main_kb, "WEBAPP_URL", "https://example.test/botflow")
    message = SimpleNamespace(answer=AsyncMock(), delete_reply_markup=AsyncMock())
    callback = SimpleNamespace(message=message, answer=AsyncMock())

    await main_bot.main_video_learning_handler(callback)

    text = message.answer.await_args.args[0]
    assert "Telegram или MAX" in text
    assert "сценарий" in text
    assert "видео" not in text
    assert message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].web_app


@pytest.mark.anyio
async def test_gift_deep_link_is_not_replaced_by_welcome(monkeypatch):
    from database.requests import access_link_rq

    redeem = AsyncMock(return_value=(True, "Подарок активирован."))
    monkeypatch.setattr(access_link_rq, "redeem_access_link", redeem)
    monkeypatch.setattr(main_bot, "create_user_if_not_exists", AsyncMock())
    message = SimpleNamespace(from_user=SimpleNamespace(id=42), answer=AsyncMock())

    await main_bot.start_command_handler(message, SimpleNamespace(args="gl_example"))

    redeem.assert_awaited_once_with("example", 42)
    message.answer.assert_awaited_once_with("Подарок активирован.", parse_mode="HTML")
