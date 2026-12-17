from datetime import datetime, timedelta, timezone
import logging
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from aiogram.methods import SendMessage, SetWebhook
from sqlalchemy import select

from conftest import headers, signed
from database.models import BotConfig, BotSubscription, ClientPayment, Lead, Subscription, User
from services import log_stream, payment_fulfillment, recurring_charge
from services.security import crypto
import main
from test_dashboard_journeys import ADMIN, OTHER, OWNER, draft, want
from test_paid_journeys import BUYER, HOOK_HEADERS, messages, paid, shop, update

pytestmark=pytest.mark.anyio


async def test_operator_account_entitlements_are_audited_and_bot_scoped(qa):
    owned=await draft(qa,name="Admin fixture owned")
    other=await draft(qa,user=OTHER,name="Admin fixture foreign")
    async with qa.db.begin() as s:
        owner=await s.scalar(select(User).where(User.telegram_id==OWNER))
        owner.subscription_auto_renew=True
        identifier=owner.id
    root=f"/api/admin/users/{identifier}"
    h=headers(ADMIN)
    action=root+"/lifetime-licenses"
    want(await qa.api.post(action,headers=headers(OWNER),json={"direction":"grant","quantity":1}),403)
    want(await qa.api.post(action,headers=h,json={"direction":"grant","quantity":2}))
    want(await qa.api.post(action,headers=h,json={"direction":"revoke","quantity":1}))
    want(await qa.api.post(action,headers=h,json={"direction":"revoke","quantity":3}),422)
    end=want(await qa.api.post(root+"/pro",headers=h,json={"days":4}))["subscription_ends_at"]
    wanted=datetime.fromisoformat(end)
    assert wanted>datetime.now(timezone.utc)+timedelta(days=3)
    want(await qa.api.post(root+"/cancel-auto-renew",headers=h))
    async with qa.db() as s:
        a=await s.get(User,identifier)
        assert a.lifetime_slots==1 and not a.subscription_auto_renew
        assert a.subscription_ends_at==wanted
    vip=want(await qa.api.post(root+"/vip",headers=h,json={"action":"grant","isPermanent":True}))
    assert vip["is_vip"] and vip["is_vip_permanent"]
    want(await qa.api.post(root+"/vip",headers=h,json={"action":"revoke"}))
    want(await qa.api.post(root+"/grant-bot-subscription",headers=h,json={"days":7,"botId":other["id"]}),422)
    want(await qa.api.post(root+"/grant-bot-subscription",headers=h,json={"days":7,"botId":owned["id"]}))
    uri=f"/api/admin/bots/{owned['id']}/subscription"
    async with qa.db() as s:
        sub=await s.scalar(select(BotSubscription).where(BotSubscription.bot_id==owned["id"]))
        assert sub and sub.ends_at and sub.status=="active"
        until=sub.ends_at
    want(await qa.api.post(uri,headers=h,json={"days":3}))
    async with qa.db() as s:
        sub=await s.scalar(select(BotSubscription).where(BotSubscription.bot_id==owned["id"]))
        assert sub.ends_at>=until+timedelta(days=3)
    want(await qa.api.delete(uri,headers=h))
    async with qa.db() as s:
        sub=await s.scalar(select(BotSubscription).where(BotSubscription.bot_id==owned["id"]))
        assert not sub or not sub.ends_at or sub.ends_at<=datetime.now(timezone.utc) or sub.status!="active"
        assert not (await s.get(User,identifier)).is_vip_permanent
    dash=want(await qa.api.get("/api/admin/overview",headers=h))
    assert dash["bots_total"]==2 and dash["users_total"]>=2
    rows=want(await qa.api.get("/api/admin/bots",headers=h))["bots"]
    assert {x["id"] for x in rows}=={owned["id"],other["id"]}
    entries=want(await qa.api.get("/api/admin/audit-log",headers=h))["entries"]
    assert any(x["action"]=="pro_extended" for x in entries)


async def test_operator_bot_permissions_webhook_and_safe_archive(qa,monkeypatch):
    config=await draft(qa)
    bid=config["id"]
    async with qa.db.begin() as s:
        bot=await s.get(BotConfig,bid)
        bot.tg_bot_id=778899
        bot.bot_token_enc=crypto.encrypt("778899:offline")
        s.add(Lead(bot_id=bid,telegram_id=BUYER,first_name="Operator fixture"))
    calls=[]
    async def transport(_bot,method,**_kw):
        assert isinstance(method,SetWebhook)
        calls.append(method)
        return True
    monkeypatch.setattr(main.app.state,"session",transport,raising=False)
    h=headers(ADMIN)
    path=f"/api/admin/bots/{bid}"
    assert not want(await qa.api.get(path+"/readiness",headers=h))["isReady"]
    out=await qa.api.post(path+"/action",headers=h,json={"action":"start"})
    assert out.status_code in {400,403,409,422}
    assert not calls
    want(await qa.api.post(path+"/action",headers=h,json={"action":"reinstall_webhook"}))
    assert len(calls)==1 and calls[0].url.endswith(f"/webhook/bots/{bid}")
    want(await qa.api.post(path+"/archive-leads",headers=headers(OWNER)),403)
    one=want(await qa.api.post(path+"/archive-leads",headers=h))
    two=want(await qa.api.post(path+"/archive-leads",headers=h))
    assert (one["archivedCount"],two["archivedCount"])==(1,0)
    async with qa.db() as s:
        assert (await s.scalar(select(Lead).where(Lead.bot_id==bid))).is_archived


async def test_gift_route_creation_redemption_reuse_and_deactivation(qa,messages):
    h=headers(ADMIN)
    url="/api/admin/access-links"
    want(await qa.api.post("/api/auth",json={"initData":signed(OWNER)}))
    want(await qa.api.post("/api/auth",json={"initData":signed(OTHER)}))
    made=want(await qa.api.post(url,headers=h,json={"kind":"period","days":7,"maxActivations":1}))
    incoming=f"/start gl_{made['token']}"
    def incoming_update(uid,seq):
        event=update(uid,seq,text=incoming)
        event["message"]["entities"][0]["length"]=6
        return event
    for i,uid in enumerate((OWNER,OWNER,OTHER),1):
        want(await qa.api.post("/webhook/main",headers=HOOK_HEADERS,json=incoming_update(uid,1400+i)))
    links=want(await qa.api.get(url,headers=h))["links"]
    assert links[0]["id"]==made["id"] and links[0]["activationsCount"]==1
    assert any(isinstance(m,SendMessage) and any(word in m.text for word in ("исчерпан","недействительна")) for _,m in messages)
    want(await qa.api.post(url+f"/{made['id']}/deactivate",headers=headers(OWNER)),403)
    want(await qa.api.post(url+f"/{made['id']}/deactivate",headers=h))
    assert not want(await qa.api.get(url,headers=h))["links"][0]["isActive"]


async def test_operations_retry_targets_verified_outbox_not_payment(qa,shop,monkeypatch):
    deliver=AsyncMock(side_effect=[RuntimeError("no access"),None])
    monkeypatch.setattr(payment_fulfillment,"send_success_message",deliver)
    want(await paid(qa,"paid-original"))
    text="/api/admin/operations"
    h=headers(ADMIN)
    pending=want(await qa.api.get(text,headers=h))
    assert any(row["payment_id"]==str(shop.initial) for row in pending["operations"])
    url=text+f"/{shop.initial}/retry"
    want(await qa.api.post(url,headers=headers(OWNER)),403)
    first=want(await qa.api.post(url,headers=h))
    assert first["access_delivered"]
    want(await qa.api.post(url,headers=h),422)
    assert deliver.await_count==2
    assert want(await qa.api.get(text,headers=h))["total"]==0
    async with qa.db() as s:
        confirmed=await s.get(ClientPayment,shop.initial)
        assert confirmed.provider_payment_id=="paid-original" and confirmed.status=="succeeded"


async def test_operator_can_list_cancel_and_no_charge_from_terminal_subscription(qa,shop,monkeypatch):
    monkeypatch.setattr(payment_fulfillment,"send_success_message",AsyncMock())
    want(await paid(qa,"paid-original"))
    async with qa.db() as s:
        sub=(await s.scalars(select(Subscription))).one()
        uid=sub.id
    path=f"/api/bots/{shop.id}/subscriptions"
    assert want(await qa.api.get(path,headers=headers(OWNER)))["total"]==1
    want(await qa.api.get(path,headers=headers(OTHER)),404)
    assert want(await qa.api.get("/api/admin/subscriptions",headers=headers(ADMIN)))["total"]==1
    action=path+f"/{uid}/cancel"
    want(await qa.api.post(action,headers=headers(OTHER)),404)
    want(await qa.api.post(action,headers=headers(OWNER)))
    admin=f"/api/admin/subscriptions/{uid}"
    provider=AsyncMock()
    monkeypatch.setattr(recurring_charge,"get_payment_provider",provider)
    want(await qa.api.post(admin+"/retry",headers=headers(ADMIN)),422)
    provider.assert_not_called()
    want(await qa.api.post(admin+"/cancel",headers=headers(ADMIN)))
    assert want(await qa.api.get("/api/admin/subscriptions?status=canceled",headers=headers(ADMIN)))["total"]==1


async def test_sse_access_and_admin_diagnostics_without_live_log_content(qa,monkeypatch):
    original=log_stream.LogBuffer()
    original.add_log(logging.LogRecord("offline",logging.INFO,"fixture",1,"only synthetic message",(),None))
    monkeypatch.setattr(log_stream,"log_buffer",original)
    async def one_frame(scope,receive,send):
        ended=False
        async def wrap(message):
            nonlocal ended
            if ended: return
            if message["type"]=="http.response.body" and message.get("body"):
                ended=True
                message={**message,"more_body":False}
            await send(message)
        return await main.app(scope,receive,wrap)
    h=headers(ADMIN)
    system=want(await qa.api.get("/api/admin/system",headers=h))
    assert isinstance(system["running"],bool) and isinstance(system["jobs"],list)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=one_frame,raise_app_exceptions=False),
                                 base_url="http://offline.test",event_hooks=qa.api.event_hooks) as client:
        for method in ("GET","POST"):
            r=await client.request(method,"/api/events",headers=headers(OWNER))
            assert r.status_code==200 and "event: connected" in r.text
            r=await client.request(method,"/api/admin/logs/stream",headers=h)
            assert r.status_code==200 and "only synthetic message" in r.text
    want(await qa.api.delete("/api/admin/logs",headers=headers(OWNER)),403)
    assert original.get_recent()
    want(await qa.api.delete("/api/admin/logs",headers=h))
    assert original.get_recent()==[]