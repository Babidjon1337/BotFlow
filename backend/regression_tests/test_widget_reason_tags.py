"""Reason tags from the real presentation helpers, using an offline Bot transport."""
import logging
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramNotFound
from aiogram.methods import SendMessage
from aiogram.types import Message

from keyboard import main_kb
from services import main_get_started, main_start_card


@pytest.mark.anyio
@pytest.mark.parametrize("card", ["start", "help"])
@pytest.mark.parametrize("case", ["flag", "asset", "malformed_asset", "bad_request", "not_found",
                                  "uncertain", "success", "other_bot", "group"])
async def test_widget_safe_diagnostics(card, case, monkeypatch, tmp_path, caplog):
    marker = "sensitive-fixture"
    bot = Bot(token="7812345:offline", session=AsyncMock())
    message = Message.model_validate({
        "message_id": 1, "date": 1700000000,
        "chat": {"id": 387654321, "type": "group" if case == "group" else "private"},
    }, context={"bot": bot})
    monkeypatch.setattr(main_kb, "WEBAPP_URL", "https://example.test/constructor")
    disabled = case in ("flag", "other_bot", "group")
    monkeypatch.setenv("BOTFLOW_PRESENTATION_MODE", "widget")
    monkeypatch.setenv("BOTFLOW_START_WIDGET", marker if disabled else "1")
    monkeypatch.setenv("BOTFLOW_HELP_WIDGET", marker if disabled else "1")
    monkeypatch.setattr(main_get_started, "_photo_cache", None)
    if case in ("asset", "malformed_asset"):
        path = tmp_path / "botflow-start-new.html"
        if case == "malformed_asset":
            path.write_bytes(b"\xff")
        monkeypatch.setattr(main_get_started, "_HTML", path)
        monkeypatch.setattr(main_start_card, "_ASSETS", tmp_path)

    err = {"bad_request": TelegramBadRequest, "not_found": TelegramNotFound}.get(case)
    if err:
        exc = err(method=SendMessage(chat_id=387654321, text=marker), message=marker)
        bot.session.side_effect = [exc, None]
    if case == "uncertain":
        bot.session.side_effect = type("sensitive_fixture_class", (Exception,), {})(marker)

    caplog.set_level(logging.INFO, logger="loggers")
    main_id = bot.id if case != "other_bot" else bot.id + 1
    if card == "help":
        await main_get_started.send_get_started(message, main_bot_id=main_id)
    else:
        sent_or_uncertain = await main_start_card.try_start_widget(
            message, main_bot_id=main_id, new=True, keyboard=main_kb.main_open_button())
        assert sent_or_uncertain == (case in ("success", "uncertain"))

    tags = {"flag": "FLAG_DISABLED", "asset": "ASSET_INVALID", "malformed_asset": "ASSET_INVALID",
            "bad_request": "TELEGRAM_BAD_REQUEST", "not_found": "TELEGRAM_NOT_FOUND",
            "uncertain": "DELIVERY_UNCONFIRMED"}
    tag = tags.get(case)
    action = "NO_RETRY" if case == "uncertain" else "FALLBACK"
    assert [r.getMessage() for r in caplog.records if r.name == "loggers"] == (
        [f"BOTFLOW_WIDGET_{action} card={card} reason={tag}"] if tag else [])
    for private in (marker, "sensitive_fixture_class", "387654321", "7812345", "example.test"):
        assert private not in caplog.text
    calls = [call.args[1].__api_method__ for call in bot.session.await_args_list]
    expected = ["sendWidget"] if case in ("bad_request", "not_found", "success", "uncertain") else []
    if card == "help" and tag and case != "uncertain":
        expected.append("sendPhoto")
    assert calls == expected
