"""Offline Telegram /start transport tests; no token, Telegram network or database access."""
import zlib
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError, TelegramNotFound, TelegramRetryAfter, TelegramServerError
from aiogram.methods import SendMessage, SendPhoto
from aiogram.types import Message

from handlers import main_bot
from keyboard import main_kb
from services.main_start_card import SendStartWidget, card, try_start_widget


@pytest.fixture
def setup(monkeypatch, tmp_path):
    from services import main_start_promo
    monkeypatch.setattr(main_start_promo, "_VIDEO", tmp_path / "no-promo.mp4")
    monkeypatch.setenv("BOTFLOW_PRESENTATION_MODE", "widget")
    monkeypatch.setenv("BOTFLOW_START_WIDGET", "1")
    monkeypatch.setattr(main_bot, "MAIN_BOT_TG_ID", 1234567)
    monkeypatch.setattr(main_bot, "_WELCOME_IMAGE", tmp_path / "absent.jpg")
    monkeypatch.setattr(main_bot, "get_user_by_tg_id", AsyncMock(return_value=None))
    monkeypatch.setattr(main_bot, "create_user_if_not_exists", AsyncMock())
    monkeypatch.setattr(main_kb, "WEBAPP_URL", "https://example.test/constructor")
    return Bot(token="1234567:offline", session=AsyncMock())


def message(bot, chat_type="private", **extra):
    return Message.model_validate({"message_id": 8, "date": 1700000000, "chat":{"id":100,"type": chat_type},
                                   "from":{"id":100,"first_name":"Demo","is_bot":False},"text":"/start",**extra},
                                  context={"bot":bot})


@pytest.mark.parametrize("old", [False, True])
@pytest.mark.anyio
async def test_widget_starts_are_single_messages_with_real_markup(setup, old):
    if old:
        main_bot.get_user_by_tg_id.return_value = SimpleNamespace(id=1)
    await main_bot.start_command_handler(message(setup))
    setup.session.assert_awaited_once()
    request = setup.session.await_args.args[1]
    assert isinstance(request, SendStartWidget) and request.__api_method__ == "sendWidget"
    assert request.allow_queries is False and request.model_dump(exclude_none=True).get("width") is None
    h, caption, _ = card(not old)
    assert h == request.html and caption == request.caption
    assert 0 < len(h.encode()) <= 32768 and len(zlib.compress(h.encode(),9)) <= 4096
    assert 0 < len(caption) <= 1024 and "<script" not in h
    buttons=request.reply_markup.inline_keyboard
    assert buttons[0][0].web_app.url == "https://example.test/constructor"
    assert buttons[0][0].text == "Открыть конструктор"
    assert len(buttons) == 2
    assert buttons[1][0].callback_data == "main_video_learning"


@pytest.mark.parametrize("error", [TelegramBadRequest, TelegramNotFound])
@pytest.mark.anyio
async def test_definitive_widget_rejection_falls_back_to_html(setup, error):
    setup.session.side_effect = [error(method=SendMessage(chat_id=100,text="test"),message="Rejected"), None]
    await main_bot.start_command_handler(message(setup))
    first,second=[c.args[1] for c in setup.session.await_args_list]
    assert isinstance(first,SendStartWidget) and isinstance(second,SendMessage)
    assert second.parse_mode == "HTML" and first.reply_markup==second.reply_markup
    assert second.text == card(True)[2]


@pytest.mark.parametrize("error", [TimeoutError, TelegramNetworkError, TelegramServerError, TelegramForbiddenError, TelegramRetryAfter])
@pytest.mark.anyio
async def test_widget_ambiguous_or_no_immediate_retry(setup, error):
    args=dict(method=SendMessage(chat_id=100,text="test"),message="test")
    exc=error() if error is TimeoutError else error(**args, **({"retry_after":5} if error is TelegramRetryAfter else {}))
    setup.session.side_effect=exc
    await main_bot.start_command_handler(message(setup))
    setup.session.assert_awaited_once()


@pytest.mark.parametrize("ctx", ["group","supergroup","channel","other_bot"])
@pytest.mark.anyio
async def test_private_main_scope_only(setup, ctx):
    allow = await try_start_widget(message(setup,"private" if ctx=="other_bot" else ctx),
                                   main_bot_id=999 if ctx=="other_bot" else setup.id,
                                   new=True,keyboard=main_kb.main_open_button())
    assert allow is False
    setup.session.assert_not_awaited()


@pytest.mark.anyio
async def test_topic_start_keeps_thread(setup):
    await main_bot.start_command_handler(message(setup,is_topic_message=True,message_thread_id=12))
    assert setup.session.await_args.args[1].message_thread_id==12


@pytest.mark.anyio
async def test_cover_then_ambiguous_error_does_not_send_text(setup, monkeypatch,tmp_path):
    p=tmp_path/"img.jpg"; p.write_bytes(b"fixture")
    monkeypatch.setattr(main_bot,"_WELCOME_IMAGE",p)
    monkeypatch.setattr(main_bot,"_welcome_file_id",None)
    setup.session.side_effect=[TelegramBadRequest(method=SendMessage(chat_id=1,text="x"),message="bad widget"),TimeoutError()]
    await main_bot.start_command_handler(message(setup))
    a,b=[c.args[1] for c in setup.session.await_args_list]
    assert isinstance(a,SendStartWidget) and isinstance(b,SendPhoto)


@pytest.mark.anyio
async def test_dispatcher_routes_start_help_and_legacy_callbacks_only_for_main(setup, monkeypatch, tmp_path):
    # Load this router with the test bot id at registration, just as on application startup.
    import importlib.util
    from aiogram import Dispatcher
    from aiogram.types import Update
    import config
    from services import main_get_started

    image = tmp_path / "guide.jpg"
    image.write_bytes(b"fixture")
    monkeypatch.setattr(main_get_started, "_IMAGE", image)
    monkeypatch.setattr(main_get_started, "_photo_cache", None)
    monkeypatch.setenv("BOTFLOW_HELP_WIDGET", "1")

    monkeypatch.setattr(config, "MAIN_BOT_TG_ID", setup.id)
    spec = importlib.util.spec_from_file_location("isolated_main_bot", main_bot.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "get_user_by_tg_id", AsyncMock(return_value=None))
    monkeypatch.setattr(module, "create_user_if_not_exists", AsyncMock())
    dp = Dispatcher()
    dp.include_router(module.main_bot_router)
    msg = message(setup).model_dump(exclude_none=True, by_alias=True)
    msg["entities"]=[{"type":"bot_command","offset":0,"length":6}]
    await dp.feed_update(setup, Update.model_validate({"update_id":1001, "message":msg},context={"bot":setup}))
    assert [c.args[1].__api_method__ for c in setup.session.await_args_list]==["sendWidget"]
    for i, name in enumerate(("main_video_learning","main_create_bot")):
        setup.session.reset_mock()
        payload={"update_id":1010+i, "callback_query":{"id":str(2000+i),"from":msg["from"],"chat_instance":"test","message":msg,"data":name}}
        await dp.feed_update(setup,Update.model_validate(payload,context={"bot":setup}))
        assert [c.args[1].__api_method__ for c in setup.session.await_args_list]==["answerCallbackQuery","sendWidget" if name == "main_video_learning" else "sendMessage"]
        reply=setup.session.await_args.args[1]
        assert len(reply.reply_markup.inline_keyboard)==1
        assert reply.reply_markup.inline_keyboard[0][0].web_app.url == "https://example.test/constructor"
        other=Bot(token="7654321:offline",session=AsyncMock())
        await dp.feed_update(other,Update.model_validate(payload,context={"bot":other}))
        other.session.assert_not_awaited()


def test_all_three_widget_assets_are_static_and_within_size_budget():
    import base64
    import re
    from html.parser import HTMLParser
    from services.main_get_started import _HTML

    class SafeSubset(HTMLParser):
        def handle_starttag(self, tag, attrs):
            assert tag not in {"script", "button", "form", "iframe", "object", "embed", "link"}
            for k, v in attrs:
                assert not k.startswith("on")
                if k in {"src", "href"}:
                    assert v.startswith("data:image/png;base64,")
                    assert len(base64.b64decode(v.split(",", 1)[1], validate=True)) <= 4096

    for document in (card(True)[0], card(False)[0], _HTML.read_text()):
        assert 0 < len(document.encode()) <= 32768
        assert len(zlib.compress(document.encode(), 9)) <= 4096
        assert not re.search(r"https?:|@import|<script|📲|🧩|🚀", document, re.I)
        SafeSubset().feed(document)
        assert document.count("<svg") >= 3


@pytest.mark.anyio
async def test_widget_native_and_legacy_serialization_matches_under_global_defaults(setup):
    import aiogram.methods as methods
    from aiogram.client.default import DefaultBotProperties
    from aiogram.client.session.aiohttp import AiohttpSession
    from services.main_start_card import LegacySendStartWidget

    setup.default = DefaultBotProperties(parse_mode="HTML", show_caption_above_media=True, protect_content=True)
    await main_bot.start_command_handler(message(setup))
    current = setup.session.await_args.args[1]
    native = getattr(methods, "SendWidget", None)
    assert type(current) is (native or LegacySendStartWidget)
    legacy = LegacySendStartWidget(**current.model_dump(exclude_none=True))
    async with AiohttpSession() as session:
        def prepared(method):
            return {k.get("name"): value for k, _, value in session.build_form_data(setup, method)._fields}
        payload = prepared(current)
        assert payload == prepared(legacy)
        assert not {"parse_mode", "show_caption_above_media", "protect_content"}.intersection(payload)
        assert payload["allow_queries"] == "false"
        assert payload["chat_id"] == "100"
