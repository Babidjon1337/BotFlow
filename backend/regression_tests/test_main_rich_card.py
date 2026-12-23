"""Fresh native Rich transport tests: no real provider, token or DB."""
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramBadRequest, TelegramNotFound
from aiogram.methods import SendRichMessage, SendMessage, SendVideo
from aiogram.types import BufferedInputFile, Message

from handlers import main_bot
from keyboard import main_kb
from services import main_get_started, main_rich_card as rich, main_start_promo


@pytest.fixture
def case(monkeypatch, tmp_path):
    import asyncio
    monkeypatch.delenv("BOTFLOW_PRESENTATION_MODE", raising=False)
    monkeypatch.setenv("BOTFLOW_START_WIDGET", "0")
    monkeypatch.setenv("BOTFLOW_HELP_WIDGET", "0")
    monkeypatch.setattr(main_bot, "MAIN_BOT_TG_ID", 1234567)
    monkeypatch.setattr(main_bot, "_WELCOME_IMAGE", tmp_path/"no-cover.jpg")
    monkeypatch.setattr(main_bot, "_OWNER_START_LOCKS",tuple(asyncio.Lock() for _ in range(64)))
    monkeypatch.setattr(main_bot, "get_user_by_tg_id", AsyncMock(return_value=None))
    monkeypatch.setattr(main_bot, "create_user_if_not_exists", AsyncMock())
    monkeypatch.setattr(main_start_promo,"_video_cache",None)
    monkeypatch.setattr(main_start_promo,"_upload_lock",asyncio.Lock())
    monkeypatch.setattr(main_get_started,"_photo_cache",None)
    monkeypatch.setattr(main_kb,"WEBAPP_URL","https://example.test/constructor")
    return Bot(token="1234567:offline",session=AsyncMock())


def msg(bot, chat_type="private"):
    return Message.model_validate({"message_id":1,"date":1700000000,
        "chat":{"id":100,"type":chat_type},"from":{"id":100,"first_name":"Demo","is_bot":False},"text":"/start"},context={"bot":bot})


def video_reply(bot):
    return Message.model_validate({"message_id":2,"date":1700000000,"chat":{"id":100,"type":"private"},
        "video":{"file_id":"fixture-video","file_unique_id":"unique","width":1920,"height":1080,"duration":19}},context={"bot":bot})


def methods(bot):
    return [c.args[1] for c in bot.session.await_args_list]


@pytest.mark.anyio
async def test_default_rich_video_first_for_new_and_existing(case, caplog):
    case.session.side_effect=[video_reply(case), None, video_reply(case), None]
    await main_bot.start_command_handler(msg(case))
    main_bot.get_user_by_tg_id.return_value=SimpleNamespace(id=1)
    await main_bot.start_command_handler(msg(case))
    first, card1, second, card2=methods(case)
    assert [r.__api_method__ for r in methods(case)]==["sendVideo","sendRichMessage","sendVideo","sendRichMessage"]
    assert isinstance(first.video,BufferedInputFile) and hashlib.sha256(first.video.data).hexdigest()=="61e6a206179ed35afb0705009b0c90567caf7c05b923a896a7d7eeebe8284bed"
    assert second.video=="fixture-video"
    assert isinstance(card1,SendRichMessage) and card1.rich_message.html and "Добро пожаловать в BotFlow" in card1.rich_message.html
    assert "С возвращением!" in card2.rich_message.html
    assert card1.rich_message.media is None and card2.rich_message.media is None
    for card in (card1,card2):
        text=card.rich_message.html
        assert all(text.count(icon)==1 for icon in ("🔌","🧩","🚀"))
        assert "<style" not in text and "<script" not in text and "<tg-emoji" not in text
    assert card1.reply_markup==card2.reply_markup and card1.reply_markup.inline_keyboard[0][0].web_app
    assert card1.reply_markup.inline_keyboard[-1][0].callback_data=="main_video_learning"
    main_bot.create_user_if_not_exists.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize("kind",["start","help"])
@pytest.mark.parametrize("error",[TelegramBadRequest,TelegramNotFound,TimeoutError])
async def test_definitive_rich_rejection_fallback_and_ambiguous_never_retry(case,kind,error,caplog):
    rejection=error("fixture secret") if error is TimeoutError else error(method=SendMessage(chat_id=100,text="fixture"),message="fixture secret")
    if kind=="start":
        main_bot.get_user_by_tg_id.return_value=SimpleNamespace(id=1)
        case.session.side_effect=[video_reply(case),rejection,None]
        await main_bot.start_command_handler(msg(case))
        names=[r.__api_method__ for r in methods(case)]
        assert names==(["sendVideo","sendRichMessage"] if error is TimeoutError else ["sendVideo","sendRichMessage","sendMessage"])
    else:
        case.session.side_effect=[rejection,None]
        await main_get_started.send_get_started(msg(case),main_bot_id=case.id)
        names=[r.__api_method__ for r in methods(case)]
        assert names==(["sendRichMessage"] if error is TimeoutError else ["sendRichMessage","sendPhoto"])
    assert "fixture secret" not in caplog.text
    if error is not TimeoutError:
        assert methods(case)[-1].reply_markup==methods(case)[-2].reply_markup


@pytest.mark.anyio
async def test_help_local_banner_serialized_as_native_multipart(case):
    await main_get_started.send_get_started(msg(case),main_bot_id=case.id)
    (request,)=methods(case)
    assert request.__api_method__=="sendRichMessage" and request.rich_message.html.startswith('<img src="tg://photo?id=help-banner"/>')
    assert request.rich_message.media[0].id=="help-banner"
    assert all(request.rich_message.html.count(icon)==1 for icon in ("🔌","🧩","🚀"))
    inner=request.rich_message.media[0].media.media
    assert isinstance(inner,BufferedInputFile) and inner.data==rich._IMAGE.read_bytes()
    form=AiohttpSession().build_form_data(case,request)
    fields={entry[0]["name"]:entry[2] for entry in form._fields}
    content=json.loads(fields["rich_message"])
    attachment=content["media"][0]["media"]["media"]
    assert attachment.startswith("attach://") and attachment[9:] in fields
    assert request.reply_markup.inline_keyboard[0][0].web_app


@pytest.mark.anyio
async def test_missing_help_banner_still_sends_text_rich(case,monkeypatch,tmp_path):
    monkeypatch.setattr(rich,"_IMAGE",tmp_path/"absent.jpg")
    await main_get_started.send_get_started(msg(case),main_bot_id=case.id)
    (request,)=methods(case);assert request.rich_message.media is None and "Давайте запустим вашего бота!" in request.rich_message.html


@pytest.mark.anyio
@pytest.mark.parametrize("mode,method",[("widget","sendWidget"),("plain","sendMessage"),("invalid","sendMessage")])
async def test_explicit_mode_and_legacy_flag(case,monkeypatch,mode,method):
    monkeypatch.setenv("BOTFLOW_PRESENTATION_MODE",mode)
    monkeypatch.setenv("BOTFLOW_START_WIDGET","1")
    case.session.side_effect=[video_reply(case),None]
    await main_bot.start_command_handler(msg(case))
    assert [r.__api_method__ for r in methods(case)]==["sendVideo",method]


@pytest.mark.anyio
@pytest.mark.parametrize("kind",["group","other_bot"])
async def test_rich_is_scoped_to_private_main(case,kind):
    message=msg(case,"group" if kind=="group" else "private")
    assert not await rich.try_rich_card(message,main_bot_id=case.id+(kind=="other_bot"),kind="start",keyboard=main_kb.main_open_button())
    case.session.assert_not_awaited()
