from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import SendMessage

from conftest import headers
from database.models import BotConfig, Lead, ClientPayment, ConnectedChat, ChatAccessGrant, Broadcast
from database.requests.client_payment_rq import get_client_payment
from services import max_access, broadcast
from services.security import crypto
from test_dashboard_journeys import draft, want, OWNER
from test_paid_journeys import shop, messages

pytestmark=pytest.mark.anyio


async def test_max_paid_group_only_confirmed_membership_and_safe_expiry(qa,monkeypatch):
    cfg=await draft(qa,"max")
    pid=uuid4()
    async with qa.db.begin() as s:
        lead=Lead(bot_id=cfg["id"],telegram_id=7812)
        s.add(lead)
        await s.flush()
        s.add_all([
            ConnectedChat(chat_id="4601",bot_id=cfg["id"],title="Internal fixtures",chat_type="group"),
            ClientPayment(id=pid,bot_id=cfg["id"],lead_id=lead.id,tariff_id="one",
                          tariff_snapshot={"name":"Test group","payment_type":"recurring",
                                           "deliverables":[{"type":"group","chatId":"4601"}],"recurring_period":"1_day"},
                          amount=Decimal("590.00"),currency="RUB",provider="yookassa",status="succeeded",
                          paid_at=datetime.now(timezone.utc),idempotence_key=str(pid)),
        ])
    state={"member":False,"addition_allowed":False,"chat_kind":"chat"}
    async def get_chat(_cid):
        return {"type":state["chat_kind"],"is_public":False}
    async def is_member(_cid,_uid):
        return state["member"]
    async def add_member(_cid,_uid):
        if state["addition_allowed"]:
            state["member"]=True
    async def remove(_cid,_uid):
        state["member"]=False
    api=SimpleNamespace(get_chat=get_chat, is_member=is_member, add_member=AsyncMock(side_effect=add_member),
       remove_member=AsyncMock(side_effect=remove), send_message=AsyncMock(),
       get_membership=AsyncMock(return_value={"is_admin":True,"permissions":["add_remove_members"]}))
    monkeypatch.setattr(max_access,"max_client",AsyncMock(return_value=api))
    payment=await get_client_payment(pid)
    with pytest.raises(ValueError,match="не подтвердил вступление"):
        await max_access.deliver_max_payment(payment)
    api.send_message.assert_not_awaited()
    async with qa.db() as s:
        assert not (await s.scalars(select(ChatAccessGrant))).all()
    state["chat_kind"]="channel"
    with pytest.raises(ValueError,match="закрытую группу"):
        await max_access.deliver_max_payment(payment)
    state["chat_kind"]="chat"
    state["addition_allowed"]=True
    await max_access.deliver_max_payment(payment)
    assert "Участие" in api.send_message.await_args.args[1] and state["member"]
    async with qa.db.begin() as s:
        grant=(await s.scalars(select(ChatAccessGrant))).one()
        assert grant.status=="active"
        grant.expires_at=datetime.now(timezone.utc)-timedelta(seconds=30)
    assert await max_access.revoke_max_grant(grant)
    assert not await max_access.revoke_max_grant(grant)
    api.remove_member.assert_awaited_once_with(4601,7812)


async def test_worker_retries_only_failed_broadcast_recipient(qa,monkeypatch):
    cfg=await draft(qa)
    bid=cfg["id"]
    async with qa.db.begin() as s:
        b=await s.get(BotConfig,bid)
        b.tg_bot_id=7193
        b.bot_token_enc=crypto.encrypt("7193:just_test")
        s.add_all([Lead(bot_id=bid,telegram_id=7801),Lead(bot_id=bid,telegram_id=7802)])
    placed=want(await qa.api.post(f"/api/bots/{bid}/broadcasts",headers=headers(OWNER),json={
        "text":"Independent offline offers","audience":"all"}))
    identifier=UUID(placed["id"])
    p="/api/broadcasts/"+placed["id"]
    attempted=[]
    fail=True
    async def transport(_bot,method,**_kw):
        assert isinstance(method,SendMessage)
        attempted.append(method.chat_id)
        if fail and method.chat_id==7802:
            raise TelegramForbiddenError(method=method,message="fixture unavailable")
        return True
    monkeypatch.setattr(broadcast,"SEND_GAP_SECONDS",0)
    async with qa.db.begin() as s:
        (await s.get(Broadcast,identifier)).status="sending"  # emulate scheduler claim
    await broadcast.run_broadcast_sending(identifier,bot_session=transport)
    first=want(await qa.api.get(p,headers=headers(OWNER)))
    assert (first["sentCount"],first["failedCount"])==(1,1)
    fail=False
    want(await qa.api.post(p+"/retry",headers=headers(OWNER)))
    async with qa.db.begin() as s:
        (await s.get(Broadcast,identifier)).status="sending"
    await broadcast.run_broadcast_sending(identifier,bot_session=transport)
    out=want(await qa.api.get(p,headers=headers(OWNER)))
    assert out["status"]=="sent" and (out["sentCount"],out["failedCount"])==(2,0)
    assert attempted.count(7801)==1 and attempted.count(7802)==2



async def test_max_webhook_archive_subscription_keeps_same_customer_management(qa,monkeypatch):
    from database.models import MaxBotConnection, Subscription
    from services import max_dialog
    config=await draft(qa,"max")
    bot_id=config["id"]; pid=uuid4()
    async with qa.db.begin() as s:
        cfg=await s.get(BotConfig,bot_id); cfg.status="active"
        lead=Lead(bot_id=bot_id,telegram_id=7812,is_archived=True)
        s.add(lead)
        await s.flush()
        s.add_all([
            Lead(bot_id=bot_id,telegram_id=7812),
            MaxBotConnection(bot_id=bot_id,max_bot_id=9012,token_enc=crypto.encrypt("fake"),
                             webhook_secret_enc=crypto.encrypt("fake-hook")),
            ClientPayment(id=pid,bot_id=bot_id,lead_id=lead.id,tariff_id="archive",
                          tariff_snapshot={"name":"Archive MAX 590","payment_type":"recurring",
                                           "recurring_period":"1_day"},
                          amount=Decimal("590.00"),currency="RUB",provider="yookassa",status="succeeded",
                          paid_at=datetime.now(timezone.utc),idempotence_key=str(pid)),
            Subscription(bot_id=bot_id,lead_id=lead.id,tariff_id="archive",initial_payment_id=pid,
                         provider="yookassa",amount=Decimal("590.00"),currency="RUB",
                         tariff_snapshot={"auto_renew":True},status="active"),
        ])
    api=SimpleNamespace(send_message=AsyncMock(),answer_callback=AsyncMock())
    monkeypatch.setattr(max_dialog,"max_client",AsyncMock(return_value=api))
    hook=f"/webhook/max/{bot_id}"
    headers_only={"X-Max-Bot-Api-Secret":"fake-hook"}
    data={"update_type":"message_created","message":{"body":{"text":"/sub"},
          "sender":{"user_id":7812},"recipient":{"chat_type":"dialog"}}}
    want(await qa.api.post(hook,headers=headers_only,json=data))
    sent=api.send_message.await_args
    assert sent.args[0]==7812 and "Archive MAX 590" in sent.args[1]
    code=sent.kwargs["buttons"][0][0]["payload"]
    assert code==f"cancel_sub:{pid}"
    for who in (7813,7812):
        data={"update_type":"message_callback","message":{"body":{"mid":"out1"},"recipient":{"chat_type":"dialog","user_id":who}},
              "callback":{"payload":code,"callback_id":f"test-{who}","user":{"user_id":who}}}
        want(await qa.api.post(hook,headers=headers_only,json=data))
        async with qa.db() as s:
            row=(await s.scalars(select(Subscription))).one()
            assert row.status==("canceled" if who==7812 else "active")