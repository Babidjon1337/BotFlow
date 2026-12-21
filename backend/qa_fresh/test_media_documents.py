from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiogram
import pytest
from sqlalchemy import select

import api_router
from conftest import headers
from database.models import BotConfig, ConnectedChat, MaxBotConnection, MediaAsset
from services import max_access, media_upload_session
from services.security import crypto
from test_dashboard_journeys import OWNER, OTHER, draft, want

pytestmark=pytest.mark.anyio
TEXT=b"Test paid deliverable. Not customer content."
FUNNEL={"version":2,"nodes":[{"id":"start","kind":"message","content":"Local start","buttonText":"Continue"}]}


async def test_tariff_delivery_file_routes_share_content_and_owner_ownership(qa,monkeypatch,tmp_path):
    b=await draft(qa)
    h=headers(OWNER)
    url=f"/api/bots/{b['id']}"
    monkeypatch.setattr(api_router,"__file__",str(tmp_path/"isolated_router.py"))
    names=set()
    for pattern in ("/tariffs/upload","/tariffs/upload-file","/upload"):
        saved=want(await qa.api.post(url+pattern,headers=h,files={"file":("fixture.txt",TEXT,"text/plain")}))
        name=saved["path"].rsplit("/",1)[-1]
        assert name not in names and saved["sizeBytes"]==len(TEXT)
        names.add(name)
        target=url+f"/tariffs/files/{name}"
        data=await qa.api.get(target,headers=h)
        assert data.status_code==200 and data.content==TEXT
        want(await qa.api.get(target,headers=headers(OTHER)),404)
    want(await qa.api.post(url+"/tariffs/upload",headers=h,files={"file":("empty.txt",b"","text/plain")}),400)


async def test_offer_is_private_upload_then_removable_public_document(qa,monkeypatch):
    b=await draft(qa)
    bid=b["id"]
    async with qa.db.begin() as s:
        row=await s.get(BotConfig,bid)
        row.bot_token_enc=crypto.encrypt("111444:offline")
        row.tg_bot_id=111444
    path=f"/api/bots/{bid}"
    h=headers(OWNER)
    file={"file":("audit-offer.txt",TEXT,"text/plain")}
    want(await qa.api.post(path+"/offer-file",headers=h,files=file),409)
    assert want(await qa.api.post(path+"/media-sync",headers=h))["mediaSyncDone"]
    fake=SimpleNamespace(send_document=AsyncMock(return_value=SimpleNamespace(document=SimpleNamespace(file_id="fixture-doc"),message_id=5)),
        delete_message=AsyncMock(),get_file=AsyncMock(return_value=SimpleNamespace(file_path="fixture-doc")),
        download_file=AsyncMock(side_effect=lambda _name,destination:destination.write(TEXT)))
    monkeypatch.setattr(aiogram,"Bot",lambda **_kw:fake)
    for route in ("/offer","/offer-file"):
        result=want(await qa.api.post(path+"/offer-file",headers=h,files=file))
        async with qa.db() as s:
            cfg=await s.get(BotConfig,bid)
            slug=cfg.offer_slug
            assert slug and cfg.offer_file_id=="fixture-doc"
        for alias in ("/api/legal","/legal"):
            external=await qa.api.get(f"{alias}/{slug}")
            assert external.status_code==200 and TEXT.decode() in external.text
        want(await qa.api.delete(path+route,headers=headers(OTHER)),404)
        want(await qa.api.delete(path+route,headers=h))
        want(await qa.api.get(f"/legal/{slug}"),404)
        assert "fixture-doc" not in str(result)


async def test_telegram_media_preview_and_large_session_only_for_owner(qa,monkeypatch):
    b=await draft(qa)
    async with qa.db.begin() as s:
        bot=await s.get(BotConfig,b["id"])
        bot.tg_bot_id=19111
        bot.bot_token_enc=crypto.encrypt("19111:offline")
        bot.username="offline_fixture_bot"
        bot.funnel_schema=FUNNEL
    h=headers(OWNER)
    p=f"/api/bots/{b['id']}"
    want(await qa.api.post(p+"/media-sync",headers=h))
    jpg=Path("assets/botflow-start.jpg").read_bytes()
    fake=SimpleNamespace(send_photo=AsyncMock(return_value=SimpleNamespace(photo=[SimpleNamespace(file_id="fixture-photo")],message_id=5)),
        delete_message=AsyncMock(),get_file=AsyncMock(return_value=SimpleNamespace(file_path="fixture-photo")),
        download_file=AsyncMock(side_effect=lambda _name,destination:destination.write(jpg)))
    monkeypatch.setattr(aiogram,"Bot",lambda **_kw:fake)
    posted=want(await qa.api.post(p+"/media?node_id=start",headers=h,
                                  files={"file":("synthetic.jpg",jpg,"image/jpeg")}))
    assert posted["fileId"]=="fixture-photo"
    preview=p+f"/media/{posted['id']}/preview"
    r=await qa.api.get(preview,headers=h)
    assert r.status_code==200 and r.content==jpg and "private" in r.headers["cache-control"]
    want(await qa.api.get(preview,headers=headers(OTHER)),404)
    sea=p+"/media-upload-session"
    made=want(await qa.api.post(sea,headers=h,json={"node_id":"start"}))
    ident=made["sessionId"]
    try:
        assert made["deepLink"].endswith(f"start=up_{ident}")
        status=want(await qa.api.get(sea+"/"+ident,headers=h))
        assert status["nodeId"]=="start" and not status["isCompleted"] and status["mediaAssets"]==[]
        want(await qa.api.get(sea+"/"+ident,headers=headers(OTHER)),404)
    finally:
        media_upload_session.cancel_all_upload_sessions()


async def test_max_connected_chat_rejects_channel_and_successful_group_checks(qa,monkeypatch):
    b=await draft(qa,"max")
    bid=b["id"]; p=f"/api/bots/{bid}"; h=headers(OWNER)
    async with qa.db.begin() as s:
        row=await s.get(BotConfig,bid)
        row.media_sync_done=True
        row.funnel_schema=FUNNEL
        s.add_all([
            ConnectedChat(bot_id=bid,chat_id="8090",title="Hidden group",chat_type="group"),
            ConnectedChat(bot_id=bid,chat_id="8091",title="Channel",chat_type="channel"),
        ])
    api=SimpleNamespace(get_chat=AsyncMock(side_effect=lambda cid:{"type":"chat" if cid==8090 else "channel","is_public":False}),
        get_membership=AsyncMock(return_value={"is_admin":True,"permissions":["add_remove_members"]}))
    monkeypatch.setattr(max_access,"max_client",AsyncMock(return_value=api))
    want(await qa.api.post(p+"/media-sync",headers=h),409)
    want(await qa.api.post(p+"/media-upload-session",headers=h,json={"node_id":"start"}),409)
    # TXT is supported by MAX now. This bot has an old media-sync flag but no MAX credential.
    raw={"file":("fixture.txt",TEXT,"text/plain")}
    disconnected=want(await qa.api.post(p+"/media?node_id=start",headers=h,files=raw),409)
    assert disconnected["detail"]=="Подключите бота MAX в разделе «Интеграции»."
    async with qa.db.begin() as s:
        s.add(MaxBotConnection(bot_id=bid,max_bot_id=9000+bid,token_enc=b"fixture-only",webhook_secret_enc=b"fixture-only"))
    api.upload_media=AsyncMock(return_value="offline-file-token")
    doc=want(await qa.api.post(p+"/media?node_id=start",headers=h,files=raw))
    assert doc["mediaType"]=="document" and doc["fileId"]=="max:"+doc["id"]
    assert "offline-file-token" not in str(doc)
    api.upload_media.assert_awaited_once_with("file",TEXT,"media.txt","text/plain")
    good=want(await qa.api.post(p+"/chat-delivery/verify",headers=h,json={"chatId":"8090"}))
    assert good["chatTitle"]=="Hidden group"
    denied=want(await qa.api.post(p+"/chat-delivery/verify",headers=h,json={"chatId":"8091"}),422)
    assert "закрытую группу" in denied["detail"]
    want(await qa.api.delete(p+"/connected-chats/8090",headers=h))
    want(await qa.api.post(p+"/chat-delivery/verify",headers=h,json={"chatId":"8090"}),422)