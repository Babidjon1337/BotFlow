from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select

import api_router
import main
from conftest import headers
from database.models import BotConfig, BotSubscription, SaasPayment, User
from services import saas_billing
from services.security import crypto
from test_dashboard_journeys import OWNER, OTHER, draft, want

pytestmark=pytest.mark.anyio
LIVE_SCHEMA={"version":2,"nodes":[
    {"id":"start","kind":"message","content":"Fixture greeting","buttonText":"Move on"},
    {"id":"payment","kind":"payment","paymentMode":"application","managerText":"Fixture request",
     "managerUrl":"https://t.me/qa_fixture_manager","tariffs":[{"id":"fixture-free","name":"Contact","price":0}]},
]}
BILL="/api/billing"


@pytest.fixture
async def gateway(qa,monkeypatch):
    monkeypatch.setattr(api_router,"BILLING_ENABLED",True)
    monkeypatch.setattr(saas_billing,"SAAS_YOOKASSA_SHOP_ID","offline-project")
    monkeypatch.setattr(saas_billing,"SAAS_YOOKASSA_SECRET_KEY","offline-billing")
    monkeypatch.setattr(main,"notify_billing_user",AsyncMock())
    prior_post=httpx.AsyncClient.post
    prior_get=httpx.AsyncClient.get
    state=SimpleNamespace(created=[],payment_states={},
                          method={"id":"fixture-card","type":"bank_card","status":"pending","saved":False,
                                  "title":"Offline sample card"},
                          card_posts=[])
    async def post(self,url,*args,**kwargs):
        if str(url)=="https://api.yookassa.ru/v3/payment_methods":
            state.card_posts.append(kwargs["json"])
            return httpx.Response(200,json={**state.method,"confirmation":{
                "confirmation_url":"https://example.test/card-binding",
            }})
        if str(url)=="https://api.yookassa.ru/v3/payments":
            assert kwargs["auth"]==("offline-project","offline-billing")
            seq=f"fixture-saas-{len(state.created)+1}"
            body=kwargs["json"]
            state.created.append((seq,body,kwargs["headers"]["Idempotence-Key"]))
            returned={"id":seq,"status":"pending","paid":False,"amount":body["amount"],
                      "metadata":body["metadata"],"confirmation":{"confirmation_url":"https://example.test/saas"}}
            state.payment_states[seq]=returned
            return httpx.Response(200,json=returned,request=httpx.Request("POST",str(url)))
        return await prior_post(self,url,*args,**kwargs)

    async def get(self,url,*args,**kwargs):
        if str(url)=="https://api.yookassa.ru/v3/payment_methods/fixture-card":
            return httpx.Response(200,json=state.method)
        if str(url).startswith("https://api.yookassa.ru/v3/payments/"):
            suffix=str(url).rsplit("/",1)[-1]
            return httpx.Response(200,json=state.payment_states[suffix]) if suffix in state.payment_states else httpx.Response(404)
        return await prior_get(self,url,*args,**kwargs)
    monkeypatch.setattr(httpx.AsyncClient,"post",post)
    monkeypatch.setattr(httpx.AsyncClient,"get",get)
    return state


async def _ready_bot(qa):
    result=await draft(qa)
    async with qa.db.begin() as s:
        b=await s.get(BotConfig,result["id"])
        b.funnel_schema=LIVE_SCHEMA
        b.tg_bot_id=987765
        b.bot_token_enc=crypto.encrypt("987765:offline")
        b.username="offline_shop_billing_bot"
    assert want(await qa.api.get(f"/api/bots/{result['id']}/readiness",headers=headers(OWNER)))["isReady"]
    return result["id"]


async def _bind(qa,gateway):
    h=headers(OWNER)
    path=BILL+"/payment-method"
    want(await qa.api.post(path+"/setup",headers=h,json={"recurringAccepted":False}),422)
    record=want(await qa.api.post(path+"/setup",headers=h,json={"recurringAccepted":True}))
    assert record["confirmationUrl"]=="https://example.test/card-binding"
    assert "amount" not in gateway.card_posts[0]
    want(await qa.api.post(path+"/confirm",headers=headers(OTHER),json={"setupId":record["setupId"]}),404)
    want(await qa.api.post(path+"/confirm",headers=h,json={"setupId":record["setupId"]}),409)
    gateway.method.update(status="active",saved=True)
    for _ in range(2):
        want(await qa.api.post(path+"/confirm",headers=h,json={"setupId":record["setupId"]}))
    cards=want(await qa.api.get(BILL+"/status",headers=h))["cards"]
    assert len(cards)==1 and "fixture-card" not in str(cards)
    return cards[0]["id"]


async def test_saved_method_activation_checks_quote_then_cancel_and_card_removal(qa,gateway):
    bid=await _ready_bot(qa)
    card=await _bind(qa,gateway)
    h=headers(OWNER)
    url=BILL+"/activate-bot"
    args={"botId":bid,"cardId":card,"email":"invoice@sample.example","confirmedAmountRub":989,
          "offerAccepted":True,"autoRenew":True}
    want(await qa.api.post(url,headers=h,json=args),409)
    assert gateway.created==[]
    args["confirmedAmountRub"]=990
    response=want(await qa.api.post(url,headers=h,json=args))
    assert response["status"]=="payment_pending"
    pid,body,_=gateway.created[0]
    assert body["amount"]["value"]=="990.00" and body["payment_method_id"]=="fixture-card"
    webhook="/webhook/billing/yookassa"
    data={"event":"payment.succeeded","object":{"id":pid}}
    gateway.payment_states[pid].update(status="succeeded",paid=True)
    want(await qa.api.post(webhook,json=data))
    async with qa.db() as s:
        sub=await s.scalar(select(BotSubscription).where(BotSubscription.bot_id==bid))
        assert sub and sub.ends_at>datetime.now(timezone.utc) and sub.auto_renew
        until=sub.ends_at
    want(await qa.api.post(webhook,json=data))
    main.notify_billing_user.assert_awaited_once()
    auto=BILL+"/auto-renew"
    want(await qa.api.post(BILL+"/cancel",headers=h,json={"botId":bid}))
    async with qa.db() as s:
        sub=await s.scalar(select(BotSubscription).where(BotSubscription.bot_id==bid))
        assert not sub.auto_renew and sub.ends_at==until
    want(await qa.api.post(auto,headers=h,json={"botId":bid,"enabled":True}))
    want(await qa.api.post(BILL+"/payment-method/remove",headers=h,json={"cardId":card}))
    async with qa.db() as s:
        sub=await s.scalar(select(BotSubscription).where(BotSubscription.bot_id==bid))
        assert not sub.auto_renew and sub.ends_at==until
    assert want(await qa.api.get(BILL+"/status",headers=h))["cards"]==[]
    assert len(gateway.created)==1


async def test_saas_checkout_verifies_amount_and_starts_paid_period_once(qa,gateway):
    bid=await _ready_bot(qa)
    h=headers(OWNER)
    data={"botId":bid,"email":"qa-billing@sample.example","confirmedAmountRub":990,
          "product":"pro","offerAccepted":True}
    path=BILL+"/checkout"
    resp=want(await qa.api.post(path,headers=h,json=data))
    assert resp["confirmationUrl"]=="https://example.test/saas"
    pid,body,_=gateway.created[0]
    assert body["metadata"]["bot_id"]==str(bid)
    assert body["receipt"]["customer"]["email"]==data["email"]
    event={"event":"payment.succeeded","object":{"id":pid}}
    verify="/webhook/billing/yookassa"
    gateway.payment_states[pid].update(status="succeeded",paid=True,amount={"value":"989.00","currency":"RUB"})
    want(await qa.api.post(verify,json=event),403)
    async with qa.db() as sql:
        assert await sql.scalar(select(BotSubscription).where(BotSubscription.bot_id==bid)) is None
    gateway.payment_states[pid]["amount"]["value"]="990.00"
    for _ in range(2):
        want(await qa.api.post(verify,json=event))
    main.notify_billing_user.assert_awaited_once()
    async with qa.db() as sql:
        sub=await sql.scalar(select(BotSubscription).where(BotSubscription.bot_id==bid))
        assert sub and not sub.auto_renew and sub.ends_at>datetime.now(timezone.utc)
        assert len((await sql.scalars(select(SaasPayment))).all())==1


async def test_gateway_connection_owned_encrypted_and_not_in_api(qa,monkeypatch):
    expected={"shop_id":"temp-fixture-shop","secret_key":"inert-fixture"}
    check=AsyncMock(side_effect=[(False,"Fixture: credentials rejected"),(True,"")])
    monkeypatch.setattr(api_router,"validate_payment_credentials",check)
    h=headers(OWNER)
    url="/api/gateway-connections"
    payload={"displayName":"Offline gateway","provider":"yookassa","credentials":expected}
    want(await qa.api.post(url,headers=h,json=payload),400)
    assert want(await qa.api.get(url,headers=h))["connections"]==[]
    made=want(await qa.api.post(url,headers=h,json=payload))
    result=want(await qa.api.get(url,headers=h))
    assert result["connections"][0]["id"]==made["id"] and "inert-fixture" not in str(result)
    assert want(await qa.api.get(url,headers=headers(OTHER)))["connections"]==[]