"""Provider-confirmed MAX membership without external connections."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from uuid import uuid4

import httpx
import pytest
from aiogram.methods import SendMessage
from sqlalchemy import select

from database.models import BotConfig, ChatAccessGrant, ClientPayment, ConnectedChat, Lead
from services import max_access, payment_fulfillment
from services.max_api import MaxAPI
from test_dashboard_journeys import want
from test_paid_journeys import BUYER, shop, messages

pytestmark = pytest.mark.anyio
GROUP = 88001
LINK = "https://max.example.test/only-configured-url"


async def configure(qa, shop, items):
    async with qa.db.begin() as s:
        bot = await s.get(BotConfig, shop.id)
        bot.platform, bot.tg_bot_id, bot.bot_token_enc = "max", None, None
        bill = await s.get(ClientPayment, shop.initial)
        bill.tariff_snapshot = {**bill.tariff_snapshot, "deliverables": items}
        s.add(ConnectedChat(bot_id=shop.id, chat_type="group", chat_id=str(GROUP), title="Offline group"))


async def pmt_event(qa, shop, provider_id="paid-original", status=200):
    return want(await qa.api.post(f"/webhook/max-payments/yookassa/{shop.id}", json={
        "event": "payment.succeeded", "object": {"id": provider_id},
    }), status)


async def test_max_payment_receipt_stays_honest_on_group_refusal_or_missing_membership(qa, shop, monkeypatch):
    await configure(qa, shop, [{"type": "group", "chatId": str(GROUP)}, {"type": "link", "url": LINK}])
    sent, calls, state = [], [], {"member": False, "result": "refuse"}

    def remote(req):
        chat = f"/chats/{GROUP}"
        route = (req.method, req.url.path)
        calls.append(route)
        if route == ("GET", chat):
            return httpx.Response(200, json={"type": "chat", "is_public": False})
        if route == ("GET", chat + "/members/me"):
            return httpx.Response(200, json={"user_id": 108, "is_admin": True,
                                              "permissions": ["add_remove_members"]})
        if route == ("GET", chat + "/members"):
            assert req.url.params["user_ids"] == str(BUYER)
            members = [{"user_id": BUYER}] if state["member"] else []
            return httpx.Response(200, json={"members": members})
        if route == ("POST", chat + "/members"):
            assert json.loads(req.content) == {"user_ids": [BUYER]}
            if state["result"] == "refuse":
                return httpx.Response(403, json={"code": "membership-denied", "message": "Synthetic refusal"})
            if state["result"] == "added":
                state["member"] = True
            return httpx.Response(200, json={"success": True})
        if route == ("POST", "/messages"):
            assert req.url.params["user_id"] == str(BUYER)
            sent.append(json.loads(req.content)["text"])
            return httpx.Response(200, json={})
        raise AssertionError(f"Unexpected synthetic MAX route: {route}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(remote)) as transport:
        api = MaxAPI("fake", client=transport)
        async def scoped(bot_id):
            assert bot_id == shop.id
            return api
        monkeypatch.setattr(max_access, "max_client", scoped)
        assert not (await payment_fulfillment.process_client_payment_fulfillment(shop.initial, None))["access_delivered"]
        assert not calls
        shop.provider["paid-original"]["metadata"]["telegram_id"] = str(BUYER + 1)
        await pmt_event(qa, shop, status=403)
        assert not calls
        shop.provider["paid-original"]["metadata"]["telegram_id"] = str(BUYER)
        await pmt_event(qa, shop)
        await pmt_event(qa, shop)  # provider replay must not bypass backoff
        assert calls.count(("POST", f"/chats/{GROUP}/members")) == 1
        assert len(sent) == 1 and "Выдача пока не завершилась" in sent[0] and "Не оплачивайте повторно" in sent[0]
        assert "Участие" not in sent[0] and LINK not in sent[0]  # no hidden link fallback
        notices = [m.text for _, m in shop.msgs if isinstance(m, SendMessage)]
        assert len(notices) == 1 and "Выдача пока не подтверждена" in notices[0]
        page = want(await qa.api.get(f"/api/checkout/{shop.initial}"))
        assert (page["platform"], page["status"]) == ("max", "succeeded")  # cash state, not access state
        async def make_due():
            async with qa.db.begin() as s:
                p = await s.get(ClientPayment, shop.initial)
                assert p.status == "succeeded" and p.fulfillment_status == "retry"
                assert p.fulfillment_next_retry_at > datetime.now(timezone.utc)
                assert not (await s.scalars(select(ChatAccessGrant))).all()
                p.fulfillment_next_retry_at = datetime.now(timezone.utc) - timedelta(seconds=2)
        await make_due()
        state["result"] = "responded_without_membership"
        assert not (await payment_fulfillment.process_client_payment_fulfillment(shop.initial, None))["access_delivered"]
        assert len(sent) == 1  # 200 on add alone does not mean membership
        await make_due()
        state["result"] = "added"
        assert (await payment_fulfillment.process_client_payment_fulfillment(shop.initial, None))["access_delivered"]
        assert "Участие в группе подтверждено" in sent[1] and LINK in sent[1]
        await pmt_event(qa, shop)
        assert len(sent) == 2  # one pending, one success; no duplicate
        async with qa.db() as s:
            grant = (await s.scalars(select(ChatAccessGrant))).one()
            assert grant.status == "active" and grant.expires_at and grant.invite_link.startswith("max:")
            assert grant.invite_link not in "\n".join(sent)


async def test_max_closed_channel_does_not_get_direct_member_or_fake_invitation(qa, shop, monkeypatch):
    await configure(qa, shop, [{"type": "group", "chatId": str(GROUP)}])
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    api = SimpleNamespace(
        get_chat=AsyncMock(return_value={"type": "channel", "is_public": False}),
        get_membership=AsyncMock(return_value={"is_admin": True, "permissions": ["add_remove_members"]}),
        add_member=AsyncMock(), is_member=AsyncMock(), send_message=AsyncMock(),
    )
    monkeypatch.setattr(max_access, "max_client", AsyncMock(return_value=api))
    await pmt_event(qa, shop)
    api.add_member.assert_not_awaited()
    api.is_member.assert_not_awaited()
    api.send_message.assert_awaited_once()
    assert "Выдача пока не завершилась" in api.send_message.await_args.args[1]
    async with qa.db() as s:
        assert (await s.get(ClientPayment, shop.initial)).fulfillment_status == "retry"
        assert not (await s.scalars(select(ChatAccessGrant))).all()


async def test_max_link_deliverable_delivers_same_configured_url_without_membership(qa, shop, monkeypatch):
    await configure(qa, shop, [{"type": "link", "url": LINK}])
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    api = SimpleNamespace(send_message=AsyncMock(), add_member=AsyncMock(), is_member=AsyncMock())
    monkeypatch.setattr(max_access, "max_client", AsyncMock(return_value=api))
    second = uuid4()
    async with qa.db.begin() as s:
        original = await s.get(ClientPayment, shop.initial)
        lead = Lead(bot_id=shop.id, telegram_id=BUYER + 1, agreed_to_tos=True)
        s.add(lead)
        await s.flush()
        s.add(ClientPayment(id=second, bot_id=shop.id, lead_id=lead.id, tariff_id=original.tariff_id,
                            tariff_snapshot=original.tariff_snapshot, status="pending", provider="yookassa",
                            currency="RUB", amount=Decimal("590.00"), idempotence_key=str(second)))
    verified = shop.provider["paid-original"]
    shop.provider["paid-second"] = {**verified, "id": "paid-second", "metadata": {
        **verified["metadata"], "client_payment_id": str(second), "telegram_id": str(BUYER + 1),
    }}
    await pmt_event(qa, shop)
    await pmt_event(qa, shop, "paid-second")
    assert [call.args[0] for call in api.send_message.await_args_list] == [BUYER, BUYER + 1]
    assert all(call.args[1].splitlines()[-1] == LINK and "Участие" not in call.args[1]
               for call in api.send_message.await_args_list)
    api.add_member.assert_not_awaited()
    api.is_member.assert_not_awaited()
    async with qa.db() as s:
        assert not (await s.scalars(select(ChatAccessGrant))).all()



async def test_max_existing_manual_membership_is_not_protected_by_separate_origin(qa, shop, monkeypatch):
    """Document present behavior; does not change membership rules."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    await configure(qa, shop, [{"type": "group", "chatId": str(GROUP)}])
    member = True  # buyer was added independently, before the order
    async def remove(_group, _buyer):
        nonlocal member
        member = False

    api = SimpleNamespace(
        get_chat=AsyncMock(return_value={"type": "chat", "is_public": False}),
        get_membership=AsyncMock(return_value={"is_admin": True, "permissions": ["add_remove_members"]}),
        is_member=AsyncMock(side_effect=lambda *_: member), add_member=AsyncMock(),
        remove_member=AsyncMock(side_effect=remove), send_message=AsyncMock(),
    )
    monkeypatch.setattr(max_access, "max_client", AsyncMock(return_value=api))
    await pmt_event(qa, shop)
    api.add_member.assert_not_awaited()
    async with qa.db.begin() as s:
        grant = (await s.scalars(select(ChatAccessGrant))).one()
        assert grant.status == "active"
        grant.expires_at = datetime.now(timezone.utc) - timedelta(seconds=2)
    assert await max_access.revoke_max_grant(grant)
    api.remove_member.assert_awaited_once_with(GROUP, BUYER)
    assert not member


async def test_max_sub_states_paid_period_without_claiming_unconfirmed_group_access(qa, shop, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from database.models import MaxBotConnection
    from services import max_dialog
    from services.max_api import MaxAPIError
    from services.security import crypto

    await configure(qa, shop, [{"type": "group", "chatId": str(GROUP)}])
    fake_secret = "fake-test-hook-only"
    async with qa.db.begin() as s:
        cfg = await s.get(BotConfig, shop.id)
        cfg.status = "active"
        s.add(MaxBotConnection(bot_id=cfg.id, max_bot_id=1740,
                               token_enc=crypto.encrypt("fake-only"), webhook_secret_enc=crypto.encrypt(fake_secret)))
    api = SimpleNamespace(
        get_chat=AsyncMock(return_value={"type": "chat", "is_public": False}),
        get_membership=AsyncMock(return_value={"is_admin": True, "permissions": ["add_remove_members"]}),
        is_member=AsyncMock(return_value=False), add_member=AsyncMock(side_effect=MaxAPIError("offline refusal")),
        send_message=AsyncMock(),
    )
    client = AsyncMock(return_value=api)
    monkeypatch.setattr(max_access, "max_client", client)
    monkeypatch.setattr(max_dialog, "max_client", client)
    await pmt_event(qa, shop)
    assert "Выдача пока не завершилась" in api.send_message.await_args.args[1]
    want(await qa.api.post(f"/webhook/max/{shop.id}", headers={"X-Max-Bot-Api-Secret": fake_secret}, json={
        "update_type": "message_created",
        "message": {"recipient": {"chat_type": "dialog", "user_id": BUYER}, "sender": {"user_id": BUYER},
                    "body": {"text": "/sub"}},
    }))
    assert api.send_message.await_count == 2
    assert api.send_message.await_args.args[0] == BUYER
    card = api.send_message.await_args.args[1]
    assert "Оплаченный период до:" in card and "Доступ до:" not in card and "Участие" not in card
    async with qa.db() as s:
        order = await s.get(ClientPayment, shop.initial)
        assert order.status == "succeeded" and order.fulfillment_status == "retry"
        assert not (await s.scalars(select(ChatAccessGrant))).all()
