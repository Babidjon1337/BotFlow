from datetime import datetime,timedelta,timezone
from decimal import Decimal
from uuid import uuid4
from unittest.mock import AsyncMock

import httpx
import pytest
from aiogram.methods import BanChatMember, SendMessage
from sqlalchemy import select

from conftest import headers
from database.models import ChatAccessGrant, ClientPayment, Lead, Subscription
from services import payment_fulfillment
from test_dashboard_journeys import OWNER, OTHER, draft, want
from test_paid_journeys import BUYER, HOOK_HEADERS, messages, paid, shop, update

pytestmark=pytest.mark.anyio


async def _confirmed(qa,shop,monkeypatch):
    monkeypatch.setattr(payment_fulfillment,"send_success_message",AsyncMock())
    want(await paid(qa,"paid-original"))
    h=headers(OWNER)
    lead=f"/api/bots/{shop.id}/leads/{shop.lid}"
    order=lead+f"/payments/{shop.initial}"
    return h,lead,order


async def test_customer_detail_hides_only_prior_inactive_purchase_can_resume_and_terminate(qa,shop,monkeypatch):
    h,lead,order=await _confirmed(qa,shop,monkeypatch)
    data=want(await qa.api.get(lead,headers=h))
    assert data["lead"]["totalPaid"]==590.0 and data["payments"][0]["autoRenew"]
    hide=order+"/hide-subscription-purchase"
    want(await qa.api.post(hide,headers=h),409)
    want(await qa.api.post(order+"/cancel-subscription",headers=headers(OTHER)),404)
    want(await qa.api.post(order+"/cancel-subscription",headers=h))
    want(await qa.api.post(hide,headers=h))
    assert want(await qa.api.get(lead,headers=h))["payments"][0]["hiddenFromPurchaseHistory"]
    want(await qa.api.post(order+"/resume-subscription",headers=h))
    resumed=want(await qa.api.get(lead,headers=h))["payments"][0]
    assert resumed["autoRenew"] and not resumed["hiddenFromPurchaseHistory"]
    want(await qa.api.post(order+"/terminate-subscription",headers=h))
    stopped=want(await qa.api.get(lead,headers=h))["payments"][0]
    assert stopped["subscriptionStatus"]=="terminated" and not stopped["canResumeAutoRenew"]
    want(await qa.api.post(order+"/resume-subscription",headers=h),409)
    async with qa.db() as s:
        assert (await s.get(ClientPayment,shop.initial)).status=="succeeded"  # termination is not a refund


async def test_owner_revokes_confirmed_membership_without_refund_or_hidden_reactivation(qa,shop,monkeypatch):
    h,lead,_=await _confirmed(qa,shop,monkeypatch)
    async with qa.db.begin() as s:
        grant=ChatAccessGrant(bot_id=shop.id,lead_id=shop.lid,client_payment_id=shop.initial,
                              chat_id="-9551",invite_link="https://example.test/synthetic-grant",
                              status="active",expires_at=datetime.now(timezone.utc)+timedelta(days=1))
        s.add(grant)
        await s.flush()
        gid=grant.id
    path=lead+"/access/revoke"
    want(await qa.api.post(path,headers=headers(OTHER)),404)
    ok=want(await qa.api.post(path,headers=h))
    assert ok["removedFromChats"]==1
    assert want(await qa.api.post(path,headers=h))["removedFromChats"]==0
    assert sum(isinstance(m,BanChatMember) for _,m in shop.msgs)==1
    async with qa.db() as s:
        assert (await s.get(ChatAccessGrant,gid)).status=="revoked"
        assert (await s.get(ClientPayment,shop.initial)).status=="succeeded"


async def test_refund_requires_provider_success_and_is_idempotent(qa,shop,monkeypatch):
    h,lead,order=await _confirmed(qa,shop,monkeypatch)
    updater=httpx.AsyncClient.post
    fail=True
    seen=[]
    async def fake_refunds(self,url,*args,**kwargs):
        if str(url)=="https://api.yookassa.ru/v3/refunds":
            seen.append(kwargs)
            return httpx.Response(200,json={"id":"synthetic-return","status":"pending" if fail else "succeeded"})
        return await updater(self,url,*args,**kwargs)
    monkeypatch.setattr(httpx.AsyncClient,"post",fake_refunds)
    path=order+"/refund"
    want(await qa.api.post(path,headers=headers(OTHER)),404)
    assert not seen
    want(await qa.api.post(path,headers=h),409)
    assert want(await qa.api.get(lead,headers=h))["lead"]["totalPaid"]==590
    fail=False
    assert want(await qa.api.post(path,headers=h))["providerRefundId"]=="synthetic-return"
    want(await qa.api.post(path,headers=h),400)
    assert len(seen)==2
    assert seen[0]["headers"]["Idempotence-Key"]==seen[1]["headers"]["Idempotence-Key"]
    assert seen[1]["json"]["amount"]=={"value":"590.00","currency":"RUB"}
    assert want(await qa.api.get(lead,headers=h))["lead"]["totalPaid"]==0
    for _ in range(2):
        want(await paid(qa,"paid-original"))  # ordinary delayed provider delivery, not a new payment
    assert want(await qa.api.get(lead,headers=h))["lead"]["totalPaid"]==0
    async with qa.db() as s:
        assert (await s.get(ClientPayment,shop.initial)).status=="refunded"
        assert (await s.scalars(select(Subscription))).one().status=="canceled"


async def test_owner_invoice_paywall_and_history_metrics_preserved_on_crm_reset(qa,shop,monkeypatch):
    h,lead,_=await _confirmed(qa,shop,monkeypatch)
    prefix=f"/api/bots/{shop.id}"
    tariff=want(await qa.api.post(prefix+"/tariffs",headers=h,json={
       "name":"Invoice fixture","price":590,"paymentType":"one_time",
    }))
    invoice=prefix+"/invoices"
    want(await qa.api.post(invoice,headers=h,json={"leadTelegramId":BUYER,"tariffIds":[str(uuid4())]}),400)
    want(await qa.api.post(invoice,headers=h,json={"leadTelegramId":BUYER,"tariffIds":[tariff["id"]]}))
    sent=[m for bid,m in shop.msgs if bid!=123456 and isinstance(m,SendMessage) and "выставлен счёт" in m.text]
    assert len(sent)==1 and "590" in sent[0].text
    assert want(await qa.api.get(prefix+"/leads",headers=h))["total"]==1
    counts=want(await qa.api.get(prefix+"/audience/summary",headers=h))
    assert counts=={"all":1,"paid":1,"unpaid":0}
    chart=want(await qa.api.get(prefix+"/stats/chart?period=month",headers=h))["points"]
    assert len(chart)==30 and sum(p["sales"] for p in chart)==1
    assert "totalTariffs" in want(await qa.api.get(prefix+"/tariffs/summary",headers=h))
    reset=want(await qa.api.delete(prefix+"/leads",headers=h))
    assert reset["archivedCount"]==1
    assert want(await qa.api.get(prefix+"/audience/summary",headers=h))["all"]==0
    assert want(await qa.api.get(lead,headers=h))["lead"]["totalPaid"]==590
    want(await qa.api.post(shop.hook,headers=HOOK_HEADERS,json=update(BUYER,1662)))
    assert any(isinstance(m,SendMessage) and "590 ₽" in m.text and "Подписка:" in m.text for _,m in shop.msgs)


async def test_client_scenario_validates_duplicate_steps_and_legacy_controls(qa):
    b=await draft(qa); h=headers(OWNER)
    root=f"/api/bots/{b['id']}"; old=f"/api/funnel/{b['id']}"
    nodes=[{"id":"start","step":"Step One","kind":"message","content":"Local start","buttonText":"Continue"}]
    want(await qa.api.post(root+"/funnel",headers=h,json={"version":2,"nodes":nodes+nodes}),422)
    first=want(await qa.api.post(root+"/funnel",headers=h,json={"version":2,"nodes":nodes}))
    assert first["funnelComplete"] is False
    saved=want(await qa.api.get(old,headers=h))
    assert saved["nodes"][0]["content"]=="Local start"
    newer=[{**nodes[0],"content":"Local restart"}]
    want(await qa.api.post(old,headers=h,json={"version":2,"nodes":newer}))
    assert want(await qa.api.get(root+"/funnel",headers=h))["nodes"][0]["content"]=="Local restart"
    r=await qa.api.post(root+"/toggle",headers=h,json={"action":"start"})
    assert r.status_code in {400,403,409}
    assert want(await qa.api.get(root,headers=h))["status"]!="active"



async def test_publish_and_pause_ready_entitled_bot_fake_telegram(qa,monkeypatch):
    import main
    from aiogram.methods import SetWebhook, DeleteWebhook
    from database.models import BotConfig, BotSubscription
    from test_billing_settings import _ready_bot
    bid=await _ready_bot(qa)
    async with qa.db.begin() as s:
        s.add(BotSubscription(bot_id=bid,status="active",amount_rub=990,auto_renew=False,
                              ends_at=datetime.now(timezone.utc)+timedelta(days=30)))
    methods=[]
    async def transport(_bot,method,**_kw):
        methods.append(method)
        assert isinstance(method,(SetWebhook,DeleteWebhook))
        return True
    monkeypatch.setattr(main.app.state,"session",transport,raising=False)
    p=f"/api/bots/{bid}";h=headers(OWNER)
    assert want(await qa.api.put(p,headers=h,json={"displayName":"Publication audit"}))["displayName"]=="Publication audit"
    assert want(await qa.api.post(p+"/toggle",headers=h,json={"action":"start"}))["botStatus"]=="active"
    assert want(await qa.api.post(p+"/toggle",headers=h,json={"action":"stop"}))["botStatus"]=="draft"
    assert [type(m) for m in methods]==[SetWebhook,DeleteWebhook]
    async with qa.db() as s:
        b=await s.get(BotConfig,bid)
        assert b.lifecycle_status=="paused" and b.pause_reason=="manual"