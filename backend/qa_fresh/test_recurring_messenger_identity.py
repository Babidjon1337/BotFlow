from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from aiogram.methods import AnswerCallbackQuery, SendMessage
import pytest
from sqlalchemy import and_, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import aliased
from unittest.mock import AsyncMock, Mock
from types import SimpleNamespace

from conftest import headers
from database.models import BotConfig, ChatAccessGrant, ClientPayment, Lead, PaymentAttempt, Subscription
from database.requests.client_payment_rq import cancel_client_payment_subscription, resume_client_payment_subscription
from database.requests.recurring_identity_rq import RecurringIdentityConflict, different_identity_contract, lock_recurring_bot
from database.requests.subscription_rq import (
    create_payment_attempt,
    create_subscription_from_payment,
    get_due_subscriptions,
)
from test_paid_journeys import BUYER, HOOK_HEADERS, SNAPSHOT, paid, shop, messages, update, want
from test_dashboard_journeys import OWNER, draft


pytestmark = pytest.mark.anyio
TARIFF = "fixture-club"
DELIVERABLE = {**SNAPSHOT, "deliverables":[{"type":"text","content":"Local PDF instructions"}]}


async def _new_payment(s, bot_id, lead_id, *, status="succeeded", tariff_id=TARIFF, paid_at=None):
    payment_id = uuid4()
    entry = ClientPayment(
        id=payment_id, bot_id=bot_id, lead_id=lead_id, tariff_id=tariff_id,
        tariff_snapshot=dict(DELIVERABLE), amount=Decimal("590.00"), currency="RUB",
        provider="yookassa", status=status, paid_at=paid_at,
        idempotence_key=str(payment_id),
    )
    s.add(entry)
    await s.flush()
    return entry


@pytest.mark.parametrize("archive", [True, False], ids=["after-crm-reset", "same-lead"])
async def test_archive_repurchase_no_second_contract_but_late_verified_payment_is_kept(qa, shop, archive):
    from handlers.user_bot import _get_lead_active_subscription_cards, _render_lead_subscription_card

    async with qa.db.begin() as s:
        (await s.get(ClientPayment,shop.initial)).tariff_snapshot = dict(DELIVERABLE)
    want(await paid(qa, "paid-original"))
    old_end = datetime.now(timezone.utc) + timedelta(days=3)
    async with qa.db.begin() as s:
        before = (await s.scalars(select(Subscription))).one()
        original_state = (before.id, before.initial_payment_id, before.status, before.next_charge_at,
                          before.provider_payment_method_id, dict(before.tariff_snapshot))
        s.add(ChatAccessGrant(
            bot_id=shop.id, lead_id=shop.lid, client_payment_id=shop.initial,
            chat_id="-10011", invite_link="https://t.me/+fake-first", status="active", expires_at=old_end,
        ))
    if archive:
        want(await qa.api.delete(f"/api/bots/{shop.id}/leads", headers=headers(OWNER)))
    async with qa.db.begin() as s:
        if archive:
            lead = Lead(bot_id=shop.id, telegram_id=BUYER, agreed_to_tos=True)
            s.add(lead)
            await s.flush()
            lead_id = lead.id
        else:
            lead_id = shop.lid
        new_payment = await _new_payment(s, shop.id, lead_id, status="pending")
        new_payment.created_at = datetime.now(timezone.utc) + timedelta(minutes=5)
        new_id = new_payment.id

    # The public checkout refuses to open a second provider payment before it is created.
    denied = await qa.api.post(f"/api/checkout/{new_id}/pay", json={"email":"fixture@example.test"})
    assert denied.status_code == 409
    assert "/sub" in denied.json()["detail"]
    async with qa.db() as s:
        assert (await s.get(ClientPayment,new_id)).provider_payment_id is None

    # A previously issued provider URL may still complete despite our check. Treat this
    # as a fully paid purchase (not a failed callback, refund, or replacement of the old contract).
    shop.provider["paid-new"] = {
        **shop.provider["paid-original"], "id":"paid-new", "payment_method":{"id":"second-binding","saved":True},
        "metadata":{"bot_id":str(shop.id),"telegram_id":str(BUYER),"client_payment_id":str(new_id)},
    }
    want(await paid(qa,"paid-new"))
    want(await paid(qa,"paid-new"))
    async with qa.db() as s:
        old = (await s.scalars(select(Subscription))).one()
        assert (old.id,old.initial_payment_id,old.status,old.next_charge_at,
                old.provider_payment_method_id,old.tariff_snapshot) == original_state
        p = await s.get(ClientPayment,new_id)
        assert p.status == "succeeded" and p.amount == Decimal("590.00")
        assert p.tariff_snapshot["auto_renew"] is False
        assert p.tariff_snapshot["duplicate_recurring_registration"] is True
        assert p.fulfillment_status == "succeeded"
        grant = (await s.scalars(select(ChatAccessGrant).where(ChatAccessGrant.client_payment_id==shop.initial))).one()
        assert grant.status == "active" and grant.expires_at == old_end
        assert len((await s.scalars(select(ClientPayment))).all()) == 2
        new_lead = p.lead_id
    with pytest.raises(RecurringIdentityConflict):
        await resume_client_payment_subscription(new_id,new_lead,shop.id,verified_method_id="second-binding")

    want(await qa.api.post(shop.hook,headers=HOOK_HEADERS,json=update(BUYER,19993)))
    cards = [m for _,m in shop.msgs if isinstance(m,SendMessage) and "Эта покупка оплачена отдельно" in m.text]
    assert cards and "Не подключено для этой покупки" in cards[-1].text
    assert any("Local PDF instructions" in m.text and "Второе автопродление не подключалось" in m.text
               for _,m in shop.msgs if isinstance(m,SendMessage))
    callbacks = [key.callback_data for row in cards[-1].reply_markup.inline_keyboard for key in row]
    assert not any(key and key.startswith("resume_sub") for key in callbacks)
    async with qa.db() as s:
        bot = await s.get(BotConfig, shop.id)
    cards = await _get_lead_active_subscription_cards(bot, telegram_id=BUYER)
    assert [p.id for p, _, _ in cards] == [new_id, shop.initial]
    _, markup = await _render_lead_subscription_card(bot_config=bot, page_idx=1, cards=cards)
    assert any(
        button.callback_data == f"cancel_sub:{shop.initial}:1"
        for row in markup.inline_keyboard for button in row
    )

    # A newer legacy renewal without a root must target the actual agreement, never
    # the paid-only receipt even when it shares the same CRM record and tariff.
    now = datetime.now(timezone.utc)
    async with qa.db.begin() as s:
        legacy = await _new_payment(s, shop.id, shop.lid, paid_at=now)
        legacy.created_at = now + timedelta(minutes=10)
        legacy.tariff_snapshot = {**SNAPSHOT, "is_recurring_renewal":True}
    cards = await _get_lead_active_subscription_cards(bot, telegram_id=BUYER)
    assert [p.id for p, _, _ in cards] == [shop.initial, new_id]


@pytest.mark.parametrize("archive", [True, False], ids=["archived-and-current", "same-lead"])
async def test_existing_duplicate_contracts_stay_visible_and_neither_auto_claims_until_resolved(qa, shop, archive):
    b = await draft(qa)
    now = datetime.now(timezone.utc)
    async with qa.db.begin() as s:
        archived = await s.get(Lead,shop.lid)
        archived.is_archived = archive
        if archive:
            archived.archived_at = now
        first = await s.get(ClientPayment,shop.initial)
        first.status = "succeeded"
        first.paid_at = now-timedelta(days=3)
        fresh = Lead(bot_id=shop.id, telegram_id=BUYER) if archive else archived
        other_actor, other_bot = (Lead(bot_id=bid, telegram_id=actor)
            for bid,actor in ((shop.id,BUYER+1),(b['id'],BUYER)))
        s.add_all([fresh,other_actor,other_bot])
        await s.flush()
        duplicate = await _new_payment(s,shop.id,fresh.id,paid_at=now)
        different_tariff = await _new_payment(s,shop.id,fresh.id,tariff_id="other-tariff",paid_at=now)
        different_actor = await _new_payment(s,shop.id,other_actor.id,paid_at=now)
        different_bot = await _new_payment(s,b['id'],other_bot.id,paid_at=now)
        contracts=[]
        for payment in (first,duplicate,different_tariff,different_actor,different_bot):
            c = Subscription(
                bot_id=payment.bot_id,lead_id=payment.lead_id,tariff_id=payment.tariff_id,
                initial_payment_id=payment.id,provider="yookassa",status="active",
                provider_payment_method_id="offline-binding",amount=payment.amount,currency=payment.currency,
                next_charge_at=now-timedelta(minutes=2),tariff_snapshot=dict(SNAPSHOT),
            )
            s.add(c)
            contracts.append(c)
        await s.flush()
        ids=[c.id for c in contracts]
        duplicate_id, fresh_id = duplicate.id, fresh.id
    assert {s.id for s in await get_due_subscriptions()} == set(ids[2:])
    for idx, cid in enumerate(ids[:2]):
        for manual in (False, True):
            with pytest.raises(ValueError,match="несколько автопродлений"):
                await create_payment_attempt(cid,"yookassa",Decimal("590.00"),"RUB",f"synthetic-{idx}-{manual}",manual=manual)

    want(await qa.api.post(shop.hook,headers=HOOK_HEADERS,json=update(BUYER,19994)))
    # Even if the first visible card is for another tariff, the buyer can discover the conflict.
    assert any(isinstance(m,SendMessage) and "списания" in m.text and "приостановлены" in m.text for _,m in shop.msgs)
    from handlers.user_bot import _get_lead_active_subscription_cards
    async with qa.db() as s:
        bot = await s.get(BotConfig,shop.id)
    cards = await _get_lead_active_subscription_cards(bot,telegram_id=BUYER)
    affected = [p for p,_,_ in cards if p.tariff_id==TARIFF]
    assert len(affected)==2 and all(p.tariff_snapshot["recurring_identity_conflict"] for p in affected)
    assert any(p.id == shop.initial and end < now for p, _, end in cards)

    async with qa.db() as s:
        assert not (await s.scalars(select(PaymentAttempt))).all()
        assert all(c.status == "active" for c in (await s.scalars(select(Subscription))).all())

    assert await cancel_client_payment_subscription(duplicate_id,fresh_id,shop.id)
    async with qa.db() as s:
        assert (await s.get(Subscription,ids[0])).status == "active"
        assert (await s.get(Subscription,ids[1])).status == "canceled"
        assert (await s.get(ClientPayment,duplicate_id)).status == "succeeded"
    assert {s.id for s in await get_due_subscriptions()} == {ids[0],*ids[2:]}
    cards = await _get_lead_active_subscription_cards(bot,telegram_id=BUYER)
    exact = {p.id: p.tariff_snapshot["auto_renew"] for p,_,_ in cards if p.tariff_id==TARIFF}
    assert exact == {shop.initial: True, duplicate_id: False}
    with pytest.raises(RecurringIdentityConflict):
        await resume_client_payment_subscription(duplicate_id,fresh_id,shop.id)


async def test_postgresql_lock_uses_no_key_update_and_query_correlation():
    session = Mock(scalar=AsyncMock(return_value=1))
    assert await lock_recurring_bot(session, 1)
    statement = session.scalar.await_args.args[0]
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert "FOR NO KEY UPDATE OF bots" in sql

    current_lead = aliased(Lead)
    statement = select(Subscription.id).join(
        current_lead, and_(current_lead.id == Subscription.lead_id, current_lead.bot_id == Subscription.bot_id)
    ).where(~different_identity_contract(current_lead))
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert "subscriptions_1.bot_id = subscriptions.bot_id" in sql
    assert "subscriptions_1.tariff_id = subscriptions.tariff_id" in sql
    assert "leads_2.telegram_id = leads_1.telegram_id" in sql
    assert "payment_attempts.subscription_id = subscriptions_1.id" in sql


async def test_old_receipt_button_does_not_claim_to_cancel_a_legacy_repointed_contract(qa, shop):
    now = datetime.now(timezone.utc)
    async with qa.db.begin() as s:
        old = await s.get(ClientPayment,shop.initial)
        old.status = "succeeded"
        old.paid_at = now
        new = await _new_payment(s,shop.id,shop.lid,paid_at=now)
        contract = Subscription(
            bot_id=shop.id, lead_id=shop.lid, user_id=BUYER, tariff_id=TARIFF,
            initial_payment_id=new.id, provider="yookassa", status="active",
            provider_payment_method_id="offline-binding", amount=new.amount, currency="RUB",
            next_charge_at=now+timedelta(days=1), tariff_snapshot=dict(SNAPSHOT),
        )
        s.add(contract)
        await s.flush()
        contract_id, new_receipt_id = contract.id, new.id

    from handlers.user_bot import _get_lead_active_subscription_cards, _render_lead_subscription_card

    async with qa.db() as s:
        bot = await s.get(BotConfig,shop.id)
    cards = await _get_lead_active_subscription_cards(bot, telegram_id=BUYER)
    pages = {p.id: index for index, (p, _, _) in enumerate(cards)}
    assert pages.keys() == {shop.initial, new_receipt_id}
    text, old_markup = await _render_lead_subscription_card(
        bot_config=bot, page_idx=pages[shop.initial], cards=cards,
    )
    assert "нет отдельного автопродления" in text
    assert not any(
        button.callback_data.startswith(("cancel_sub:", "resume_sub:"))
        for row in old_markup.inline_keyboard for button in row if button.callback_data
    )

    r = await qa.api.post(
        f"/api/bots/{shop.id}/leads/{shop.lid}/payments/{shop.initial}/cancel-subscription",
        headers=headers(OWNER),
    )
    assert r.status_code == 409 and "актуальную подписку" in r.json()["detail"]
    want(await qa.api.post(
        shop.hook, headers=HOOK_HEADERS,
        json=update(BUYER, 19995, callback=f"cancel_sub:{shop.initial}"),
    ))
    assert any(isinstance(m,AnswerCallbackQuery) and m.show_alert and "актуальную подписку" in m.text
               for _,m in shop.msgs)
    async with qa.db() as s:
        actual = await s.get(Subscription,contract_id)
        assert actual.status == "active" and actual.next_charge_at == now+timedelta(days=1)
        assert (await s.get(ClientPayment,shop.initial)).tariff_snapshot.get("auto_renew",True) is True


@pytest.mark.parametrize("platform", ["telegram", "max"])
@pytest.mark.parametrize("peer_state", ["active", "issued"])
async def test_expiring_archived_access_respects_paid_fresh_entry_only(qa, monkeypatch, platform, peer_state):
    from services import chat_access, max_access

    target, other = (await draft(qa))["id"], (await draft(qa))["id"]
    now = datetime.now(timezone.utc)
    chat = "-1007788"
    async with qa.db.begin() as s:
        for ident in (target, other):
            (await s.get(BotConfig,ident)).platform = platform
        old = Lead(bot_id=target, telegram_id=BUYER, is_archived=True)
        fresh = Lead(bot_id=target, telegram_id=BUYER)
        different_actor = Lead(bot_id=target, telegram_id=BUYER+1)
        different_bot = Lead(bot_id=other, telegram_id=BUYER)
        s.add_all((old,fresh,different_actor,different_bot))
        await s.flush()
        grants, orders = [], []
        for index, lead in enumerate((old,fresh,different_actor,different_bot)):
            p = await _new_payment(s,lead.bot_id,lead.id,paid_at=now)
            orders.append(p)
            grants.append(ChatAccessGrant(
                bot_id=lead.bot_id, lead_id=lead.id, client_payment_id=p.id, chat_id=chat,
                invite_link=f"max:fixture:{index}" if platform=="max" else f"https://t.me/+offline-{index}",
                status=peer_state if index==1 else "active",
                expires_at=now-timedelta(minutes=1) if index==0 else now+timedelta(days=1),
            ))
        s.add_all(grants)
        await s.flush()
        old_grant, peer_id, peer_payment = grants[0], grants[1].id, orders[1].id

    if platform=="telegram":
        api = SimpleNamespace(
            revoke_chat_invite_link=AsyncMock(return_value=True),
            get_chat_member=AsyncMock(side_effect=[SimpleNamespace(status="member"),SimpleNamespace(status="left")]),
            ban_chat_member=AsyncMock(return_value=True),
        )
        remove = api.ban_chat_member
        result = await chat_access.expire_telegram_chat_grant(api,old_grant)
        assert not result and api.revoke_chat_invite_link.await_count==1
    else:
        api = SimpleNamespace(is_member=AsyncMock(side_effect=[True,False]),remove_member=AsyncMock())
        monkeypatch.setattr(max_access,"max_client",AsyncMock(return_value=api))
        remove = api.remove_member
        assert not await max_access.revoke_max_grant(old_grant)

    remove.assert_not_awaited()
    async with qa.db.begin() as s:
        assert (await s.get(ChatAccessGrant,old_grant.id)).status == "expired"
        assert (await s.get(ChatAccessGrant,peer_id)).status == peer_state
        # Even if a stale grant still looks usable, its refunded payment cannot
        # preserve access. The unrelated paid grants in the database must not count.
        (await s.get(ClientPayment,peer_payment)).status="refunded"
        (await s.get(ChatAccessGrant,old_grant.id)).status="active"

    if platform=="telegram":
        assert await chat_access.expire_telegram_chat_grant(api,old_grant) == BUYER
    else:
        assert await max_access.revoke_max_grant(old_grant)
    remove.assert_awaited_once()
