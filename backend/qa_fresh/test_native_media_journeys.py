"""Fresh staging, reuse and cross-surface validation with real handlers but local transports."""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select
from conftest import headers
from test_dashboard_journeys import OWNER,want
from test_messenger_media_delivery import setup_bot,upload
from database.models import BotConfig, Lead, MediaAsset, ScheduledTask
from database.requests import broadcast_rq, user_rq
from services import broadcast, max_access, max_dialog, scheduler
from services.max_api import MaxAPI

pytestmark=pytest.mark.anyio
MEDIA={
    "video":("clip.mp4","video/mp4",bytes.fromhex("000000186674797069736f6d0000000069736f6d6d703432"),"https://omub.okcdn.ru/upload.do?ticket=fake"),
    "audio":("track.mp3","audio/mpeg",bytes.fromhex("fffb9000")+bytes(413),"https://omu.okcdn.ru/upload.do?ticket=fake"),
    "file":("note.pdf","application/pdf",b"%PDF-1.6\nfixture\n%%EOF\n","https://fu.oneme.ru/api/upload.do?ticket=fake"),
}

async def native(qa,mp):
    bid,lid,_,_,old=await setup_bot(qa,"max",mp);await old._client.aclose()
    uploads=[];sends=[];tickets=[]
    def api(req):
        if req.url.path=="/uploads":
            kind=req.url.params["type"];tickets.append(kind)
            if kind=="image": return httpx.Response(200,json={"url":"https://iu.oneme.ru/uploadImage?fake=1"})
            return httpx.Response(200,json={"url":MEDIA[kind][3],**({} if kind=="file" else {"token":"opaque-"+kind})})
        if req.url.host=="iu.oneme.ru":
            uploads.append("image"); return httpx.Response(200,json={"photos":{"f":{"token":"opaque-image"}}})
        assert req.url.path in ("/messages","/answers")
        if req.url.path=="/messages": sends.append((int(req.url.params["user_id"]),json.loads(req.content)))
        return httpx.Response(200,json={})
    def cdn(req):
        assert req.method=="POST" and "authorization" not in req.headers
        kind=next(k for k,(_,_,_,dest) in MEDIA.items() if str(req.url)==dest)
        uploads.append(kind)
        return httpx.Response(200,json={"fileId":15,"token":"opaque-file"}) if kind=="file" else httpx.Response(200,content=b"<retval>1</retval>")
    api_client=httpx.AsyncClient(transport=httpx.MockTransport(api))
    mx=MaxAPI("fixtures",client=api_client,upload_transport=httpx.MockTransport(cdn))
    mp.setattr(max_access,"max_client",AsyncMock(return_value=mx))
    mp.setattr(max_dialog,"max_client",AsyncMock(return_value=mx))
    return bid,lid,mx,uploads,sends,tickets

async def put(qa,bid,kind,target):
    name,mime,body,_=MEDIA[kind]
    return await upload(qa,bid,target,body=body,fname=name,mime=mime)

@pytest.mark.parametrize("kind",list(MEDIA))
async def test_staged_once_broadcast_two_recipients(qa,monkeypatch,kind):
    bid,_,mx,uploads,sends,tickets=await native(qa,monkeypatch);h=headers(OWNER)
    async with qa.db.begin() as s:s.add(Lead(bot_id=bid,telegram_id=2223))
    staged=want(await put(qa,bid,kind,"broadcast"))
    assert not sends and uploads==tickets==[kind] and staged["fileId"]=="max:"+staged["id"]
    assert "opaque-" not in str(staged) and "ticket=" not in str(staged)
    async with qa.db() as s:
        row=await s.get(MediaAsset,UUID(staged["id"]));assert row.bot_id==bid and row.telegram_file_id=="max:opaque-"+kind
        assert row.file_name==MEDIA[kind][0] and row.node_id=="broadcast"
    p=f"/api/bots/{bid}/broadcasts"; button={"type":"consult","url":"https://example.test/contact"}
    if kind=="audio":want(await qa.api.post(p,headers=h,json={"mediaAssetIds":[staged["id"]],"text":"x","button":button}),400)
    if kind in ("audio","file"):
        img=want(await upload(qa,bid,"broadcast"));want(await qa.api.post(p,headers=h,json={"text":"x","mediaAssetIds":[staged["id"],img["id"]]}),400)
    body={"text":"","mediaAssetIds":[staged["id"]],**({"button":button} if kind!="audio" else {})}
    want(await qa.api.post(p,headers=h,json=body));claim=await broadcast_rq.claim_queued_broadcast()
    assert await broadcast.run_broadcast_sending(claim.id)=="sent"
    await broadcast.run_broadcast_sending(claim.id)
    assert sorted(uid for uid,_ in sends)==[2222,2223] and uploads.count(kind)==1 and tickets.count(kind)==1
    for _,msg in sends:
        assert msg["attachments"][0]=={"type":kind,"payload":{"token":"opaque-"+kind}}
        assert len(msg["attachments"])==(1 if kind=="audio" else 2)
    await mx._client.aclose()

@pytest.mark.parametrize("kind",["video","file"])
async def test_start_then_followup_reuse_without_owner_messages(qa,monkeypatch,kind):
    bid,lid,mx,uploads,sends,tickets=await native(qa,monkeypatch)
    first=want(await put(qa,bid,kind,"start"));second=want(await put(qa,bid,kind,"follow1"))
    want(await put(qa,bid,"audio","follow1"),415)
    want(await put(qa,bid,kind,"tariff:new"),415)
    assert uploads==tickets==[kind,kind] and not sends and first["id"]!=second["id"]
    async with qa.db.begin() as s:
        cfg=await s.get(BotConfig,bid)
        cfg.status="active"  # runtime only handles a published bot, not an editor draft
        for n in cfg.funnel_schema["nodes"]:
            assert n["mediaFileId"].startswith("max:") and n["mediaAssets"][0]["fileName"]==MEDIA[kind][0]
    await max_dialog.handle_update(cfg,{"update_type":"bot_started","user":{"user_id":2222}},None)
    assert len(sends)==1 and sends[0][1]["attachments"][0]["type"]==kind
    async with qa.db.begin() as s:
        task=(await s.scalars(select(ScheduledTask))).one()
        assert task.step_to_send=="follow1"
        task.execute_at=datetime.now(timezone.utc)-timedelta(seconds=1)
    await scheduler.check_reminders_job();await scheduler.check_reminders_job()
    assert [uid for uid,_ in sends]==[2222,2222]
    assert [m["attachments"][0]["payload"]["token"] for _,m in sends]==["opaque-"+kind]*2
    assert uploads==tickets==[kind,kind]
    await mx._client.aclose()

async def test_invalid_upload_before_provider_and_cross_module_guards(qa,monkeypatch):
    bid,_,mx,uploads,sends,tickets=await native(qa,monkeypatch)
    want(await upload(qa,bid,"broadcast",body=b"no mp3",fname="music.mp3",mime="audio/mpeg"),415)
    assert uploads==sends==tickets==[]
    real=want(await put(qa,bid,"file","follow1"))
    want(await upload(qa,bid,"follow1"),422)
    want(await put(qa,bid,"video","follow1"),422)
    want(await qa.api.post(f"/api/bots/{bid}/broadcasts",headers=headers(OWNER),json={"text":"hi","mediaAssetIds":[real["id"]]}),400)
    assert uploads==tickets==["file"] and not sends
    await mx._client.aclose()
