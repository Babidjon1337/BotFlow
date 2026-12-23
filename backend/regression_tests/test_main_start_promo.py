"""Offline video transport tests using real aiogram methods."""
import asyncio
import hashlib
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import SendVideo
from aiogram.types import BufferedInputFile, Message

from handlers import main_bot
from keyboard import main_kb
from services import main_start_promo as promo


def _msg(bot, uid=123, kind="private"):
    return Message.model_validate({
        "message_id": 1, "date": 1700000000, "chat": {"id": uid, "type": kind},
        "from": {"id": uid, "first_name": "demo", "is_bot": False}, "text": "/start",
    }, context={"bot": bot})


def _video(bot, file_id="promo-id"):
    return Message.model_validate({
        "message_id": 2, "date": 1700000000, "chat": {"id": 123, "type": "private"},
        "video": {"file_id": file_id, "file_unique_id": "unique-id", "width": 1920,
                  "height": 1080, "duration": 19},
    }, context={"bot": bot})


def _requests(bot):
    return [c.args[1] for c in bot.session.await_args_list]


@pytest.fixture
def case(monkeypatch, tmp_path):
    p = tmp_path / "promo.mp4"
    p.write_bytes(b"fixture video")
    monkeypatch.setattr(promo, "_VIDEO", p)
    monkeypatch.setattr(promo, "_video_cache", None)
    monkeypatch.setattr(promo, "_upload_lock", asyncio.Lock())
    monkeypatch.setattr(main_bot, "_OWNER_START_LOCKS", tuple(asyncio.Lock() for _ in range(64)))
    monkeypatch.setenv("BOTFLOW_PRESENTATION_MODE", "widget")
    monkeypatch.setenv("BOTFLOW_START_WIDGET", "1")
    monkeypatch.setattr(main_bot, "MAIN_BOT_TG_ID", 1234567)
    monkeypatch.setattr(main_bot, "_WELCOME_IMAGE", tmp_path / "no-cover.jpg")
    monkeypatch.setattr(main_bot, "get_user_by_tg_id", AsyncMock(return_value=None))
    monkeypatch.setattr(main_bot, "create_user_if_not_exists", AsyncMock())
    monkeypatch.setattr(main_kb, "WEBAPP_URL", "https://example.test/constructor")
    return Bot(token="1234567:offline", session=AsyncMock())


@pytest.mark.anyio
async def test_new_and_returning_get_video_then_widget(case):
    case.session.side_effect = [_video(case), None, _video(case), None, _video(case), None]
    await main_bot.start_command_handler(_msg(case, 101))
    await main_bot.start_command_handler(_msg(case, 102))
    main_bot.get_user_by_tg_id.return_value = SimpleNamespace(id=1)
    await main_bot.start_command_handler(_msg(case, 101))
    upload, widget, cached, widget2, returning_video, returning = _requests(case)
    assert [r.__api_method__ for r in _requests(case)] == [
        "sendVideo", "sendWidget", "sendVideo", "sendWidget", "sendVideo", "sendWidget"]
    assert isinstance(upload.video, BufferedInputFile) and upload.video.data == promo._VIDEO.read_bytes()
    assert cached.video == returning_video.video == "promo-id"
    assert upload.supports_streaming and cached.supports_streaming
    assert upload.parse_mode is None
    for method in (upload, cached, returning_video):
        assert method.caption is None
        form = AiohttpSession().build_form_data(case, method)
        assert "caption" not in {part.get("name") for part, _, _ in form._fields}
    assert widget.reply_markup == widget2.reply_markup == returning.reply_markup
    assert "Ваш рабочий кабинет" in returning.html
    assert promo._video_cache == (case.id, hashlib.sha256(upload.video.data).hexdigest(), "promo-id")


@pytest.mark.anyio
@pytest.mark.parametrize("old_key", ["other_bot", "different_hash"])
async def test_incompatible_cache_not_used(case, monkeypatch, old_key):
    digest = hashlib.sha256(promo._VIDEO.read_bytes()).hexdigest()
    monkeypatch.setattr(promo, "_video_cache",
                        (case.id + 1 if old_key == "other_bot" else case.id,
                         digest if old_key == "other_bot" else "0" * 64, "foreign-id"))
    case.session.side_effect = [_video(case, "fresh"), None]
    await main_bot.start_command_handler(_msg(case))
    video, widget = _requests(case)
    assert isinstance(video.video, BufferedInputFile)
    assert widget.__api_method__ == "sendWidget"
    assert promo._video_cache == (case.id, digest, "fresh")


@pytest.mark.anyio
@pytest.mark.parametrize("upload_ok", [True, False])
async def test_stale_id_reuploads_at_most_once(case, monkeypatch, upload_ok):
    digest = hashlib.sha256(promo._VIDEO.read_bytes()).hexdigest()
    monkeypatch.setattr(promo, "_video_cache", (case.id, digest, "stale"))
    failure = TelegramBadRequest(method=SendVideo(chat_id=123, video="stale"), message="no leak")
    case.session.side_effect = [failure, _video(case, "fresh") if upload_ok else failure, None]
    await main_bot.start_command_handler(_msg(case))
    stale, upload, widget = _requests(case)
    assert stale.video == "stale" and isinstance(upload.video, BufferedInputFile)
    assert widget.__api_method__ == "sendWidget"
    assert promo._video_cache == ((case.id, digest, "fresh") if upload_ok else None)


@pytest.mark.anyio
@pytest.mark.parametrize("cached", [True, False])
@pytest.mark.parametrize("error", ["network", "timeout"])
async def test_uncertain_never_resends_video_and_still_welcomes(case, monkeypatch, caplog, cached, error):
    if cached:
        monkeypatch.setattr(promo, "_video_cache", (case.id,
            hashlib.sha256(promo._VIDEO.read_bytes()).hexdigest(), "known"))
    failure = (TelegramNetworkError(method=SendVideo(chat_id=123, video="x"),
                                    message="sensitive-fixture") if error == "network"
               else TimeoutError("sensitive-fixture"))
    case.session.side_effect = [failure, None]
    await main_bot.start_command_handler(_msg(case))
    assert [r.__api_method__ for r in _requests(case)] == ["sendVideo", "sendWidget"]
    assert "BOTFLOW_PROMO_NO_RETRY" in caplog.text
    assert "sensitive-fixture" not in caplog.text


@pytest.mark.anyio
@pytest.mark.parametrize("state", ["missing", "reject", "empty"])
async def test_video_unavailable_keeps_welcome(case, monkeypatch, tmp_path, state):
    if state == "missing":
        monkeypatch.setattr(promo, "_VIDEO", tmp_path / "missing.mp4")
    elif state == "empty":
        promo._VIDEO.write_bytes(b"")
    else:
        case.session.side_effect = [TelegramBadRequest(method=SendVideo(chat_id=123, video="x"),
                                                       message="rejected"), None]
    await main_bot.start_command_handler(_msg(case))
    assert [r.__api_method__ for r in _requests(case)] == (
        ["sendVideo", "sendWidget"] if state == "reject" else ["sendWidget"])
    assert promo._video_cache is None


@pytest.mark.anyio
@pytest.mark.parametrize("wrong_scope", ["group", "other_bot"])
async def test_only_private_main_can_send_promo(case, wrong_scope):
    msg = _msg(case, kind="group" if wrong_scope == "group" else "private")
    await promo.send_start_promo(msg, main_bot_id=case.id + (wrong_scope == "other_bot"))
    case.session.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("gift_ok", [True, False])
async def test_gift_flow_without_video(case, monkeypatch, gift_ok):
    from database.requests import access_link_rq
    monkeypatch.setattr(access_link_rq, "redeem_access_link", AsyncMock(return_value=(gift_ok, "Подарок")))
    await main_bot.start_command_handler(_msg(case), SimpleNamespace(args="gl_fixture"))
    assert [r.__api_method__ for r in _requests(case)] == (
        ["sendMessage"] if gift_ok else ["sendMessage", "sendWidget"])


def test_packaged_original_video():
    data = (Path(__file__).resolve().parents[1] / "assets" / "botflow-start-promo.mp4").read_bytes()
    assert data[4:8] == b"ftyp"
    assert hashlib.sha256(data).hexdigest() == "61e6a206179ed35afb0705009b0c90567caf7c05b923a896a7d7eeebe8284bed"


@pytest.mark.anyio
async def test_widget_rejection_after_video_preserves_constructor(case):
    from aiogram.methods import SendMessage
    case.session.side_effect = [
        _video(case),
        TelegramBadRequest(method=SendMessage(chat_id=123, text="x"), message="widget rejected"),
        None,
    ]
    await main_bot.start_command_handler(_msg(case))
    video, widget, fallback = _requests(case)
    assert [r.__api_method__ for r in (video, widget, fallback)] == [
        "sendVideo", "sendWidget", "sendMessage"]
    assert fallback.reply_markup == widget.reply_markup
    assert len(fallback.reply_markup.inline_keyboard) == 2


@pytest.mark.anyio
async def test_no_video_id_in_response_is_never_cached(case):
    case.session.side_effect = [None, None]
    await main_bot.start_command_handler(_msg(case))
    assert promo._video_cache is None
    assert [r.__api_method__ for r in _requests(case)] == ["sendVideo", "sendWidget"]


@pytest.mark.anyio
async def test_concurrent_cold_cache_one_upload_and_unlocked_cached_send(case):
    entered = asyncio.Event()
    release = asyncio.Event()

    async def transport(bot, request, **kwargs):
        if request.__api_method__ == "sendVideo":
            if isinstance(request.video, BufferedInputFile):
                assert promo._upload_lock.locked()
                entered.set()
                await release.wait()
            else:
                assert not promo._upload_lock.locked()
                assert request.video == "shared"
            return _video(bot, "shared")
        return None

    case.session.side_effect = transport
    one = asyncio.create_task(main_bot.start_command_handler(_msg(case, 101)))
    await asyncio.wait_for(entered.wait(), 1)
    two = asyncio.create_task(main_bot.start_command_handler(_msg(case, 102)))
    await asyncio.sleep(.01)
    release.set()
    await asyncio.wait_for(asyncio.gather(one, two), 1)
    videos = [r for r in _requests(case) if isinstance(r, SendVideo)]
    assert len(videos) == 2 and isinstance(videos[0].video, BufferedInputFile)
    assert videos[1].video == "shared"
    assert sum(r.__api_method__ == "sendWidget" for r in _requests(case)) == 2


@pytest.mark.anyio
async def test_upload_lock_busy_does_not_block_welcome(case, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="loggers")
    monkeypatch.setattr(promo, "_UPLOAD_WAIT_SECONDS", .01)
    await promo._upload_lock.acquire()
    try:
        await asyncio.wait_for(main_bot.start_command_handler(_msg(case)), 1)
    finally:
        promo._upload_lock.release()
    assert [r.__api_method__ for r in _requests(case)] == ["sendWidget"]
    assert "reason=UPLOAD_BUSY" in caplog.text


@pytest.mark.anyio
async def test_two_concurrent_same_owner_one_creation_and_video_for_each_start(case):
    create_entered = asyncio.Event()
    create_release = asyncio.Event()
    video_entered = asyncio.Event()
    video_release = asyncio.Event()
    owners = set()

    async def lookup(uid):
        return SimpleNamespace(id=uid) if uid in owners else None

    async def create(uid):
        create_entered.set()
        await create_release.wait()
        owners.add(uid)

    async def transport(bot, request, **kwargs):
        if request.__api_method__ == "sendVideo":
            video_entered.set()
            await video_release.wait()
            return _video(bot)
        return None

    main_bot.get_user_by_tg_id.side_effect = lookup
    main_bot.create_user_if_not_exists.side_effect = create
    case.session.side_effect = transport
    one = asyncio.create_task(main_bot.start_command_handler(_msg(case, 101)))
    await asyncio.wait_for(create_entered.wait(), 1)
    two = asyncio.create_task(main_bot.start_command_handler(_msg(case, 101)))
    await asyncio.sleep(.01)
    assert main_bot.get_user_by_tg_id.await_count == 1
    create_release.set()
    await asyncio.wait_for(video_entered.wait(), 1)
    # The DB lock is released before transport. The second start may wait on the
    # bounded cold-cache lock, but cannot create the same owner or upload twice.
    await asyncio.sleep(.01)
    assert main_bot.get_user_by_tg_id.await_count == 2
    video_release.set()
    await asyncio.wait_for(asyncio.gather(one, two), 1)
    requests = _requests(case)
    videos = [r for r in requests if r.__api_method__ == "sendVideo"]
    assert len(videos) == 2 and isinstance(videos[0].video, BufferedInputFile)
    assert videos[1].video == "promo-id"
    assert sum(r.__api_method__ == "sendWidget" for r in requests) == 2
    main_bot.create_user_if_not_exists.assert_awaited_once_with(101)


@pytest.mark.anyio
async def test_busy_owner_lock_bounded_and_no_identifier_logged(case, monkeypatch, caplog):
    uid = 87654321
    lock = main_bot._OWNER_START_LOCKS[uid % len(main_bot._OWNER_START_LOCKS)]
    monkeypatch.setattr(main_bot, "_OWNER_START_WAIT_SECONDS", .01)
    await lock.acquire()
    try:
        await asyncio.wait_for(main_bot.start_command_handler(_msg(case, uid)), 1)
    finally:
        lock.release()
    assert [r.__api_method__ for r in _requests(case)] == ["sendMessage"]
    assert "reason=TIMEOUT" in caplog.text and str(uid) not in caplog.text
    main_bot.get_user_by_tg_id.assert_not_awaited()


@pytest.mark.anyio
async def test_returning_owner_first_start_after_restart_uploads_video(case):
    main_bot.get_user_by_tg_id.return_value = SimpleNamespace(id=1)
    case.session.side_effect = [_video(case, "restart-id"), None]
    await main_bot.start_command_handler(_msg(case))
    first, second = _requests(case)
    assert [first.__api_method__, second.__api_method__] == ["sendVideo", "sendWidget"]
    assert isinstance(first.video, BufferedInputFile) and first.video.data == promo._VIDEO.read_bytes()
    assert "Ваш рабочий кабинет" in second.html
    main_bot.create_user_if_not_exists.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("old", [False, True])
async def test_widget_disabled_video_first_then_welcome(case, monkeypatch, old):
    if old:
        main_bot.get_user_by_tg_id.return_value = SimpleNamespace(id=1)
    monkeypatch.setenv("BOTFLOW_START_WIDGET", "0")
    case.session.side_effect = [_video(case), None]
    await main_bot.start_command_handler(_msg(case))
    first, second = _requests(case)
    assert [first.__api_method__, second.__api_method__] == ["sendVideo", "sendMessage"]
    assert second.reply_markup.inline_keyboard[0][0].web_app
    assert ("Ваш рабочий кабинет" if old else "Бот для продаж") in second.text


@pytest.mark.anyio
async def test_existing_owner_video_uncertain_never_resends_and_card_still_sent(case):
    main_bot.get_user_by_tg_id.return_value = SimpleNamespace(id=1)
    case.session.side_effect = [TimeoutError("fixture"), None]
    await main_bot.start_command_handler(_msg(case))
    assert [r.__api_method__ for r in _requests(case)] == ["sendVideo", "sendWidget"]
    assert promo._video_cache is None
