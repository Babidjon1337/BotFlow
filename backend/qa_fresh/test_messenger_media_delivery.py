"""Fresh, signed owner API → synthetic media provider → actual queue and delivery methods."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import aiogram
import httpx
import pytest
from aiogram.methods import SendPhoto, SendMessage
from sqlalchemy import select
from conftest import headers
from test_dashboard_journeys import OWNER, OTHER, draft, want
from database.models import BotConfig, Broadcast, Lead, MaxBotConnection, MediaAsset, ScheduledTask
from database.requests import broadcast_rq, media_rq, max_bot_rq, user_rq
from services import broadcast, max_access, max_dialog, scheduler
from services.max_api import MaxAPI, MaxAPIError
from services.security import crypto

pytestmark = pytest.mark.anyio
PHOTO = Path(__file__).resolve().parents[1] / "assets" / "botflow-start.jpg"
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000b49444154789c636000020000050001a5f645400000000049454e44ae426082")
STEP = {"id":"follow1","step":"Напоминание","kind":"reminder","content":"<b>Напоминание</b>","delay_seconds":60}
START = {"id":"start","step":"Старт","kind":"message","content":"Старт","buttonText":"Дальше"}

async def setup_bot(qa, platform, monkeypatch):
    cfg = await draft(qa, platform)
    bid = cfg["id"]
    async with qa.db.begin() as s:
        bot = await s.get(BotConfig, bid)
        bot.media_sync_done = True
        bot.funnel_schema = {"version":2,"nodes":[START,STEP]}
        if platform == "max":
            s.add(MaxBotConnection(bot_id=bid,max_bot_id=9000+bid,token_enc=b"synthetic",webhook_secret_enc=b"synthetic"))
        else:
            bot.tg_bot_id = 1234567
            bot.bot_token_enc = crypto.encrypt("1234567:offline")
        lead = Lead(bot_id=bid,telegram_id=2222)
        s.add(lead)
        await s.flush()
        lid = lead.id
    sent = []
    def transport(req):
        if req.url.path == "/uploads":
            return httpx.Response(200,json={"url":"https://iu.oneme.ru/test-upload"})
        if req.url.host == "iu.oneme.ru":
            assert req.url.path == "/test-upload"
            return httpx.Response(200,json={"photos":{"f":{"token":"opaque-offline"}}})
        assert req.url.path == "/messages"
        sent.append((int(req.url.params["user_id"]), json.loads(req.content)))
        return httpx.Response(200,json={})
    mx = MaxAPI("fake",client=httpx.AsyncClient(transport=httpx.MockTransport(transport)))
    monkeypatch.setattr(max_access,"max_client",AsyncMock(return_value=mx))
    async def tg_transport(_bot, method, **kwargs):
        sent.append((method.chat_id,method))
        return True
    monkeypatch.setattr(scheduler,"shared_scheduler_session",tg_transport)
    cache = SimpleNamespace(send_photo=AsyncMock(return_value=SimpleNamespace(
        photo=[SimpleNamespace(file_id="offline_telegram_file")],message_id=8)),delete_message=AsyncMock())
    monkeypatch.setattr(aiogram,"Bot",lambda **kw:cache)
    monkeypatch.setattr(broadcast,"SEND_GAP_SECONDS",0)
    return bid,lid,sent,tg_transport,mx

async def upload(qa, bid, node, *, who=OWNER, body=None, fname="pic.jpg", mime="image/jpeg"):
    return await qa.api.post(f"/api/bots/{bid}/media", params={"node_id":node},
                             headers=headers(who), files={"file":(fname,PHOTO.read_bytes() if body is None else body,mime)})

@pytest.mark.parametrize("platform",["telegram","max"])
@pytest.mark.parametrize("scenario",["text","photo","both"])
async def test_real_broadcast_flow(qa,monkeypatch,platform,scenario):
    bid,_,sent,session,mx=await setup_bot(qa,platform,monkeypatch)
    path=f"/api/bots/{bid}/broadcasts"; h=headers(OWNER)
    want(await qa.api.post(path,headers=h,json={"text":"   "}),400)
    ids=[]
    if scenario != "text":
        asset=want(await upload(qa,bid,"broadcast"))
        ids=[asset["id"]]
        assert "opaque-offline" not in str(asset)
        async with qa.db() as s:
            nodes=(await s.get(BotConfig,bid)).funnel_schema["nodes"]
            assert nodes == [START,STEP]  # uploading broadcast must not write funnel
    text="" if scenario == "photo" else "Обычное сообщение"
    button={"type":"consult","url":"https://example.test/contact","text":"Автор"}
    data={"text":text,"mediaAssetIds":ids,"audience":"all","button":button}
    if scenario=="both":
        data["scheduledAt"]=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
    created=want(await qa.api.post(path,headers=h,json=data))
    if scenario=="both":
        assert created["status"]=="scheduled" and await broadcast_rq.claim_queued_broadcast() is None
        async with qa.db.begin() as s:
            (await s.get(Broadcast,UUID(created["id"]))).scheduled_at=datetime.now(timezone.utc)-timedelta(seconds=5)
    claimed=await broadcast_rq.claim_queued_broadcast()
    assert claimed.id==UUID(created["id"]) and not sent
    assert await broadcast.run_broadcast_sending(claimed.id,bot_session=session)=="sent"
    count=len(sent)
    assert await broadcast.run_broadcast_sending(claimed.id,bot_session=session)=="sent" and len(sent)==count
    assert all(chat==2222 for chat,_ in sent)
    if platform=="max":
        assert len(sent)==1
        msg=sent[0][1]
        assert msg.get("text","")==text
        parts=msg["attachments"]
        assert [p["payload"]["token"] for p in parts if p["type"]=="image"] == (["opaque-offline"] if ids else [])
        assert parts[-1]["type"]=="inline_keyboard"
    else:
        assert (any(isinstance(m,SendPhoto) and m.photo=="offline_telegram_file" for _,m in sent)) == bool(ids)
        if text: assert any(isinstance(m,SendMessage) and m.text==text and m.reply_markup for _,m in sent)
        if not text: assert any(m.reply_markup for _,m in sent)
    await mx._client.aclose()

@pytest.mark.parametrize("platform",["telegram","max"])
@pytest.mark.parametrize("photo,kind",[(False,"reminder"),(True,"reminder"),(True,"message")])
async def test_saved_reminder_delivered_from_scheduler(qa,monkeypatch,platform,photo,kind):
    bid,lid,sent,session,mx=await setup_bot(qa,platform,monkeypatch)
    if kind == "message":
        async with qa.db.begin() as s:
            (await s.get(BotConfig,bid)).funnel_schema={"version":2,"nodes":[START,{**STEP,"kind":"message"}]}
    if photo: want(await upload(qa,bid,"follow1"))
    await user_rq.create_reminder(bid,lid,"start")
    assert await user_rq.get_reminder_tasks()==[]
    async with qa.db.begin() as s:
        planned=(await s.scalars(select(ScheduledTask))).one()
        assert planned.step_to_send=="follow1"
        planned.execute_at=datetime.now(timezone.utc)-timedelta(seconds=1)
    await scheduler.check_reminders_job()
    await scheduler.check_reminders_job()  # no second dispatch
    assert len(sent)==1 and sent[0][0]==2222
    msg=sent[0][1]
    if platform=="max":
        assert msg["text"]=="Напоминание" and msg["attachments"][-1]["type"]=="inline_keyboard"
        assert [p["payload"]["token"] for p in msg["attachments"] if p["type"]=="image"]==(["opaque-offline"] if photo else [])
    else:
        assert isinstance(msg,SendPhoto if photo else SendMessage) and msg.reply_markup
        assert 'Напоминание' in (msg.caption if photo else msg.text)
    await mx._client.aclose()

async def test_max_rejects_bad_files_or_foreign_targets_before_queue(qa,monkeypatch):
    bid,_,sent,_,mx=await setup_bot(qa,"max",monkeypatch)
    want(await upload(qa,bid,"broadcast",who=OTHER),404)
    want(await upload(qa,bid,"typo"),404)
    for fname,mime,body,code in [
        ("v.mp4","video/mp4",b"video",415),("fake.jpg","image/jpeg",b"not an image",415),
        ("large.jpg","image/jpeg",b"x"*(10*1024*1024+1),413)]:
        want(await upload(qa,bid,"broadcast",fname=fname,mime=mime,body=body),code)
    valid=want(await upload(qa,bid,"broadcast",body=PNG,fname="photo.png",mime="image/png"))
    node=want(await upload(qa,bid,"start"))
    other=await draft(qa,"telegram",user=OTHER)
    root=f"/api/bots/{bid}/broadcasts"
    async with qa.db.begin() as s:
        t=MediaAsset(bot_id=other["id"],node_id="broadcast",media_type="photo",telegram_file_id="offline_tg")
        wrong=MediaAsset(bot_id=bid,node_id="broadcast",media_type="photo",telegram_file_id="offline_tg")
        s.add_all([t,wrong]);await s.flush()
        bad=[str(t.id),str(wrong.id),str(uuid4()),node["id"]]
    for ident in bad:
        want(await qa.api.post(root,headers=headers(OWNER),json={"text":"photo","mediaAssetIds":[ident]}),400)
    created=want(await qa.api.post(root,headers=headers(OWNER),json={"text":"photo","mediaAssetIds":[valid["id"]]}))
    async with qa.db.begin() as s:
        row=await s.get(Broadcast,UUID(created["id"]))
        row.media_asset_ids=[bad[0]]  # corrupted snapshot after validation: no send
    claimed=await broadcast_rq.claim_queued_broadcast()
    await broadcast.run_broadcast_sending(claimed.id)
    out=want(await qa.api.get(f"/api/broadcasts/{created['id']}",headers=headers(OWNER)))
    assert not sent and out["failedCount"]==1 and not out["sentCount"]
    await mx._client.aclose()

async def test_max_retries_only_processing_rejections(qa,monkeypatch):
    bid,_,sent,_,mx=await setup_bot(qa,"max",monkeypatch)
    asset=want(await upload(qa,bid,"broadcast")); root=f"/api/bots/{bid}/broadcasts"; h=headers(OWNER)
    want(await qa.api.post(root,headers=h,json={"text":"x"*4001}),400)
    created=want(await qa.api.post(root,headers=h,json={"text":"hi","mediaAssetIds":[asset["id"]]}))
    claimed=await broadcast_rq.claim_queued_broadcast()
    assert claimed.id==UUID(created["id"])
    rejected=MaxAPIError("not processed yet",code="attachment.not.ready")
    send=AsyncMock(side_effect=[rejected,{}]); monkeypatch.setattr(mx,"send_message",send)
    now=datetime.now(timezone.utc)
    assert await broadcast.run_broadcast_sending(claimed.id)=="scheduled" and send.await_count==1
    assert await broadcast_rq.claim_queued_broadcast() is None
    async with qa.db.begin() as s:
        row=await s.get(Broadcast,claimed.id)
        assert row.scheduled_at >= now+timedelta(seconds=30) and row.sent_count==row.failed_count==0
        row.scheduled_at=now-timedelta(seconds=1)
    assert (await broadcast_rq.claim_queued_broadcast()).id==claimed.id
    assert await broadcast.run_broadcast_sending(claimed.id)=="sent" and send.await_count==2
    assert send.await_args_list[0]==send.await_args_list[1]
    await broadcast.run_broadcast_sending(claimed.id); assert send.await_count==2
    # A transport timeout is ambiguous: no immediate replay, no automatic requeue.
    want(await qa.api.post(root,headers=h,json={"text":"hi","mediaAssetIds":[asset["id"]]}))
    claimed=await broadcast_rq.claim_queued_broadcast(); send.side_effect=httpx.ReadTimeout("uncertain")
    assert await broadcast.run_broadcast_sending(claimed.id)=="failed" and send.await_count==3
    assert await broadcast_rq.claim_queued_broadcast() is None
    await mx._client.aclose()
