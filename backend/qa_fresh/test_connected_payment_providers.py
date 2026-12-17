from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import hmac
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import aiogram
import pytest
from sqlalchemy import select

import main
from conftest import headers
from database.models import BotConfig, ClientPayment, Lead, PaymentAttempt, Subscription
from services import max_access, payment_fulfillment, recurring_charge
from services.security import crypto
from test_dashboard_journeys import OWNER, ADMIN, draft, want
from test_paid_journeys import BUYER, messages, paid, shop

pytestmark=pytest.mark.anyio


@pytest.mark.parametrize("provider",["robokassa","prodamus"])
async def test_provider_notification_aliases_and_duplicate_delivery(qa,messages,monkeypatch,provider):
    built=await draft(qa)
    bid=built["id"]; target=uuid4()
    async with qa.db.begin() as s:
        b=await s.get(BotConfig,bid)
        b.tg_bot_id=208812
        b.payment_provider=provider
        settings={"password_2":"test-fixture-password","hash_algorithm":"sha256"} if provider=="robokassa" else {"webhook_secret":"offline-prodamus-fixture"}
        b.payment_creds_enc=crypto.encrypt(json.dumps(settings))
        lead=Lead(bot_id=bid,telegram_id=BUYER)
        s.add(lead)
        await s.flush()
        s.add(ClientPayment(id=target,bot_id=bid,lead_id=lead.id,tariff_id="fixture-provider",
                            tariff_snapshot={"name":"Provider fixture","payment_type":"one_time"},
                            amount=Decimal("590.00"),currency="RUB",provider=provider,status="pending",idempotence_key=str(target)))
    send=AsyncMock()
    monkeypatch.setattr(payment_fulfillment,"send_success_message",send)
    base=f"/webhook/payments/{provider}"
    if provider=="robokassa":
        tag={"shp_bot_id":str(bid),"shp_client_payment_id":str(target),"shp_telegram_id":str(BUYER)}
        plain=":".join(["590.00","46949",settings["password_2"],*(f"{key}={value}" for key,value in sorted(tag.items()))])
        signed=hashlib.sha256(plain.encode()).hexdigest()
        form={"OutSum":"590.00","InvId":"46949",**tag}
        want(await qa.api.post(base,data=form),403)
        push={"data":{**form,"SignatureValue":signed}}
    else:
        form={"order_num":str(target),"order_id":"synthetic-pm-590","payment_status":"paid",
              "tg_user_id":str(BUYER),"sum":"590.00"}
        body=json.dumps(form,sort_keys=True,separators=(",",":")).encode()
        signed=hmac.new(settings["webhook_secret"].encode(),body,hashlib.sha256).hexdigest()
        want(await qa.api.post(base,json=form),403)
        push={"content":body,"headers":{"content-type":"application/json","Sign":signed}}
    for url in (base,base+"/",base+"/208812/"):
        response=await qa.api.post(url,**push)
        assert response.status_code==200, response.text
        if provider=="robokassa":
            assert response.text=="OK46949"
    send.assert_awaited_once()
    async with qa.db() as s:
        p=await s.get(ClientPayment,target)
        assert p.status=="succeeded" and p.fulfillment_status=="succeeded"


async def test_max_payment_mirrors_verified_store_and_uses_max_delivery(qa,shop,monkeypatch):
    async with qa.db.begin() as s:
        cfg=await s.get(BotConfig,shop.id)
        cfg.platform="max"; cfg.tg_bot_id=None; cfg.bot_token_enc=None
        p=await s.get(ClientPayment,shop.initial)
        p.tariff_snapshot={**p.tariff_snapshot,"deliverables":[{"type":"text","content":"Offline contents"}]}
    api=SimpleNamespace(send_message=AsyncMock())
    monkeypatch.setattr(max_access,"max_client",AsyncMock(return_value=api))
    path=f"/webhook/max-payments/yookassa/{shop.id}"
    payload={"event":"payment.succeeded","object":{"id":"paid-original"}}
    for url in (path,path+"/"):
        want(await qa.api.post(url,json=payload))
    api.send_message.assert_awaited_once()
    assert "Offline contents" in api.send_message.await_args.args[1]
    async with qa.db() as s:
        p=await s.get(ClientPayment,shop.initial)
        assert p.status=="succeeded" and p.fulfillment_status=="succeeded"


async def test_operator_manual_retry_uses_same_paid_row_without_real_charge(qa,shop,monkeypatch):
    monkeypatch.setattr(payment_fulfillment,"send_success_message",AsyncMock())
    want(await paid(qa,"paid-original"))
    async with qa.db.begin() as s:
        sub=(await s.scalars(select(Subscription))).one()
        sid=sub.id
        sub.next_charge_at=datetime.now(timezone.utc)-timedelta(minutes=2)
    provider=AsyncMock(return_value=SimpleNamespace(
        status="succeeded",success=True,provider_payment_id="successful-manual-fixture",error_code=None))
    monkeypatch.setattr(recurring_charge,"get_payment_provider",lambda _: SimpleNamespace(charge_recurring=provider))
    fake=SimpleNamespace(send_message=AsyncMock(),session=SimpleNamespace(close=AsyncMock()))
    monkeypatch.setattr(aiogram,"Bot",lambda **_kw:fake)
    monkeypatch.setattr(payment_fulfillment,"_notify_owner",AsyncMock())
    url=f"/api/admin/subscriptions/{sid}/retry"
    want(await qa.api.post(url,headers=headers(OWNER)),403)
    want(await qa.api.post(url,headers=headers(ADMIN)))
    provider.assert_awaited_once()
    assert fake.send_message.await_args.kwargs["chat_id"]==BUYER
    async with qa.db() as s:
        attempt=(await s.scalars(select(PaymentAttempt))).one()
        assert attempt.status=="succeeded" and len((await s.scalars(select(ClientPayment))).all())==2