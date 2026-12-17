from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

from database.models import Base, ChatAccessGrant, ClientPayment, Lead, Subscription
from database.requests import chat_access_rq, client_payment_rq, user_rq
from handlers import user_bot


@compiles(JSONB, "sqlite")
def _sqlite_jsonb(_type, _compiler, **_kw):
    return "JSON"


def _message(telegram_id=101, tg_bot_id=11, chat_type="private"):
    return SimpleNamespace(
        bot=SimpleNamespace(id=tg_bot_id), from_user=SimpleNamespace(id=telegram_id),
        chat=SimpleNamespace(type=chat_type), answer=AsyncMock(), edit_text=AsyncMock(),
    )


def _callback(command, payment_id, telegram_id=101, tg_bot_id=11):
    message = _message(telegram_id, tg_bot_id)
    return SimpleNamespace(
        bot=message.bot, from_user=message.from_user, message=message, answer=AsyncMock(),
        data=f"{command}:{payment_id}",
    )


@pytest.fixture
async def billing(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[
            Lead.__table__, ClientPayment.__table__, Subscription.__table__, ChatAccessGrant.__table__,
        ]))

    for module in (client_payment_rq, chat_access_rq, user_rq):
        monkeypatch.setattr(module, "async_session", sessions)
    monkeypatch.setattr(user_bot, "get_bot_by_tg_id", AsyncMock(side_effect=lambda bot: SimpleNamespace(id=bot-10)))
    now = datetime.now(timezone.utc)
    rows = {}
    async with sessions.begin() as session:
        session.add_all([
            Lead(id=1, telegram_id=101, bot_id=1, is_archived=True),
            Lead(id=2, telegram_id=101, bot_id=1, is_archived=False),  # New funnel entry
            Lead(id=3, telegram_id=102, bot_id=1, is_archived=True),
            Lead(id=4, telegram_id=101, bot_id=2, is_archived=True),
            Lead(id=5, telegram_id=103, bot_id=1, is_archived=False),
        ])
        for i, lead, bot, name, status in (
            (1, 1, 1, "Доступ в клуб", "active"),
            (3, 3, 1, "Чужой покупатель", "active"),
            (5, 4, 2, "Чужой бот", "active"),
            (7, 1, 1, "Прекращённый тариф", "terminated"),
            (9, 5, 1, "Обычная подписка", "active"),
        ):
            initial_id, renewal_id, sub_id = uuid4(), uuid4(), uuid4()
            snapshot = {"name": name, "payment_type": "recurring", "recurring_period": "1_day"}
            for order, pid, paid, event in [
                (i, initial_id, now-timedelta(days=1, hours=1), snapshot),
                (i+1, renewal_id, now-timedelta(hours=1),
                 {**snapshot, "is_recurring_renewal": True, "initial_subscription_payment_id": str(initial_id)}),
            ]:
                session.add(ClientPayment(
                    id=pid, provider_order_number=order, bot_id=bot, lead_id=lead, tariff_id=f"tariff-{i}",
                    tariff_snapshot=event, amount=Decimal("590.00"), currency="RUB", provider="yookassa",
                    status="succeeded", paid_at=paid, created_at=paid, idempotence_key=str(pid),
                ))
            session.add(Subscription(
                id=sub_id, bot_id=bot, lead_id=lead, user_id={1: 101, 3: 102, 4: 101, 5: 103}[lead],
                status=status, amount=Decimal("590.00"), currency="RUB", tariff_id=f"tariff-{i}",
                initial_payment_id=initial_id, provider="yookassa", tariff_snapshot=snapshot,
                provider_payment_method_id="test-only",
            ))
            rows[lead, status] = (initial_id, renewal_id, sub_id)
        # Original purchase and a verified renewal must render just one card.
        first, _, _ = rows[1, "active"]
        session.add(ChatAccessGrant(
            bot_id=1, lead_id=1, client_payment_id=first, chat_id="-1001",
            invite_link="https://example.test/placeholder", status="issued", expires_at=now+timedelta(days=1),
        ))
    yield sessions, rows
    await engine.dispose()


@pytest.mark.anyio
async def test_sub_shows_renewal_for_archived_lead_not_empty_fresh_lead(billing):
    _, rows = billing
    initial, _, _ = rows[1, "active"]
    message = _message()
    await user_bot.cmd_subscriptions(message)
    text = message.answer.await_args.args[0]
    assert "Доступ в клуб" in text
    assert "590 ₽" in text
    assert "Чужой" not in text and "Прекращённый" not in text
    assert "Подписка 1 из" not in text
    keys = [b.callback_data for row in message.answer.await_args.kwargs["reply_markup"].inline_keyboard for b in row]
    assert keys == [f"cancel_sub:{initial}", f"refresh_chat:{initial}"]


@pytest.mark.anyio
async def test_can_cancel_same_buyer_on_archived_lead_but_not_other_identity(billing):
    sessions, rows = billing
    initial, renewal, sub_id = rows[1, "active"]
    terminated_id, _, terminated_sub = rows[1, "terminated"]

    for forbidden in (
        _callback("cancel_sub", initial, telegram_id=102),
        _callback("cancel_sub", initial, tg_bot_id=12),
        _callback("cancel_sub", renewal),
        _callback("resume_sub", terminated_id),
    ):
        await (user_bot.cb_resume_subscription(forbidden) if forbidden.data.startswith("resume")
               else user_bot.cb_cancel_subscription(forbidden))
        forbidden.message.edit_text.assert_not_awaited()
        assert forbidden.answer.await_args.kwargs.get("show_alert")
    async with sessions() as session:
        assert (await session.get(Subscription, sub_id)).status == "active"

    allowed = _callback("cancel_sub", initial)
    await user_bot.cb_cancel_subscription(allowed)
    assert "Доступ в клуб" in allowed.message.edit_text.await_args.args[0]
    assert "Автопродление: ❌ Отключено" in allowed.message.edit_text.await_args.args[0]
    async with sessions() as session:
        assert (await session.get(Subscription, sub_id)).status == "canceled"
        assert (await session.get(Subscription, terminated_sub)).status == "terminated"
        assert (await session.get(Lead, 1)).is_archived
        assert not (await session.get(Lead, 2)).is_archived


@pytest.mark.anyio
async def test_sub_does_not_disclose_purchases_in_group(billing):
    message = _message(telegram_id=103, chat_type="supergroup")
    await user_bot.cmd_subscriptions(message)
    text = message.answer.await_args.args[0]
    assert "личном чате" in text and "590" not in text
    assert "reply_markup" not in message.answer.await_args.kwargs


@pytest.mark.anyio
async def test_resume_archived_buyer_on_same_original_purchase(billing):
    sessions, rows = billing
    initial, _, sub_id = rows[1, "active"]
    await user_bot.cb_cancel_subscription(_callback("cancel_sub", initial))
    resumed = _callback("resume_sub", initial)
    await user_bot.cb_resume_subscription(resumed)
    assert "Автопродление: ✅ Включено" in resumed.message.edit_text.await_args.args[0]
    async with sessions() as session:
        candidate = await session.get(Subscription, sub_id)
        assert candidate.status == "active"
        assert candidate.initial_payment_id == initial
        assert candidate.provider_payment_method_id == "test-only"
