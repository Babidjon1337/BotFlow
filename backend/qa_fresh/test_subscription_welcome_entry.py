"""Offline MAX/Telegram welcome and subscription navigation checks."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from itertools import count
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from aiogram.methods import EditMessageReplyMarkup, SendMessage
from sqlalchemy import ColumnDefault, select

import main
from database.models import BotConfig, ChatAccessGrant, ClientPayment, Lead, MaxBotConnection, PaymentAttempt, Subscription
from services import max_access, max_dialog
from services.security import crypto
from conftest import headers
from test_dashboard_journeys import OWNER, draft, want
from test_paid_journeys import HOOK_HEADERS, messages, update

pytestmark = pytest.mark.anyio
BUYER = 682781
TITLE = "Закрытый клуб QA"
HELLO = "Добро пожаловать: 590 ₽"
OFFER = "Описание тарифа фикстуры"
EMPTY = "У вас нет активных подписок в этом боте."
SUB_BUTTON = "my_subscriptions"


async def configured(qa, platform, *, legal=False, cta="Хочу", hybrid=False):
    cfg = await draft(qa, platform)
    bid = cfg["id"]
    tg_id = 682000 + bid
    items = [{"type": "link", "url": "https://example.test/paid-material"}]
    tariff = want(await qa.api.post(f"/api/bots/{bid}/tariffs", headers=headers(OWNER), json={
        "name": TITLE, "price": 590, "description": OFFER, "paymentType": "recurring",
        "recurringPeriod": "1_day", "deliverables": items,
    }))
    tariff_id = tariff["id"]
    async with qa.db.begin() as s:
        row = await s.get(BotConfig, bid)
        row.status = "active"
        row.offer_url = "https://docs.example.test/offer" if legal else None
        row.payment_provider = "yookassa"
        row.payment_creds_enc = crypto.encrypt(json.dumps({"shop_id": "never_real", "secret_key": "fake"}))
        row.funnel_schema = {"version": 2, "nodes": [
            {"id": "start", "step": "start", "kind": "message", "content": HELLO,
             "buttonText": cta, "buttonText2": "Написать менеджеру"},
            {"id": "payment", "step": "payment", "kind": "payment",
             "paymentMode": "hybrid" if hybrid else "auto",
             "managerUrl": "https://example.test/manager" if hybrid else "",
             "tariffs": [{"id": tariff_id, "name": TITLE, "price": 590, "description": OFFER,
                          "paymentType": "recurring", "recurringPeriod": "1_day",
                          "deliverables": items}]},
            {"id": "success", "step": "success", "kind": "delivery", "content": "Оплачено"},
        ]}
        if platform == "max":
            s.add(MaxBotConnection(bot_id=bid, max_bot_id=tg_id, token_enc=crypto.encrypt("fake"),
                                   webhook_secret_enc=crypto.encrypt("fake-hook")))
        else:
            row.tg_bot_id = tg_id
            row.bot_token_enc = crypto.encrypt(f"{tg_id}:synthetic")
    return SimpleNamespace(bid=bid, tg_id=tg_id, tariff=tariff_id, platform=platform)


def buttons(outbound):
    return [button for row in outbound[1] for button in row]


def payloads(outbound):
    return [button[1] for button in buttons(outbound)]


@pytest.fixture
async def harness(qa, messages, monkeypatch):
    outbound = []
    sends = {}
    transport = main.app.state.session

    async def session(bot, method, **kwargs):
        if isinstance(method, EditMessageReplyMarkup):
            return True
        result = await transport(bot, method, **kwargs)
        if isinstance(method, SendMessage):
            keyboard = method.reply_markup.inline_keyboard if method.reply_markup else []
            sends.setdefault(bot.id, []).append((method.text, [[(b.text, b.callback_data or b.url) for b in row]
                                                                for row in keyboard]))
        return result

    session.close = AsyncMock()
    monkeypatch.setattr(main.app.state, "session", session)

    async def max_send(uid, text, buttons=None, **kwargs):
        outbound.append((uid, text, [[(b["text"], b.get("payload") or b.get("url")) for b in row]
                                    for row in (buttons or [])]))
        return {}

    fake_max = SimpleNamespace(send_message=max_send, answer_callback=AsyncMock())
    monkeypatch.setattr(max_dialog, "max_client", AsyncMock(return_value=fake_max))
    monkeypatch.setattr(max_access, "max_client", AsyncMock(return_value=fake_max))

    async def interact(cfg, *, text=None, click=None, user=BUYER, seq=1):
        if cfg.platform == "telegram":
            prior = len(sends.get(cfg.tg_id, []))
            data = update(user, seq, text=text or "/start", callback=click)
            want(await qa.api.post(f"/webhook/bots/{cfg.bid}", headers=HOOK_HEADERS, json=data))
            return sends.get(cfg.tg_id, [])[prior:]
        prior = len(outbound)
        user_data = {"user_id": user, "first_name": "Fixture"}
        message = {"body": {"mid": f"mid.{seq}", "text": text}, "sender": user_data,
                   "recipient": {"chat_type": "dialog", "user_id": user}}
        if click:
            data = {"update_type": "message_callback", "message": message,
                    "callback": {"user": user_data, "payload": click, "callback_id": f"fixture-{seq}"}}
        elif text == "/start":
            data = {"update_type": "bot_started", "user": user_data}
        else:
            data = {"update_type": "message_created", "message": message}
        want(await qa.api.post(f"/webhook/max/{cfg.bid}", headers={"X-Max-Bot-Api-Secret": "fake-hook"}, json=data))
        assert all(uid == user for uid, _, _ in outbound[prior:])
        return [(msg, rows) for _, msg, rows in outbound[prior:]]

    return SimpleNamespace(interact=interact, max=outbound, tg=sends)


async def verified_webhook(qa, cfg, pid, monkeypatch):
    metadata = {"bot_id": str(cfg.bid), "client_payment_id": str(pid), "telegram_id": str(BUYER + 1)}
    shop_reads = []

    async def provider_get(self, url, **kwargs):
        assert str(url) == "https://api.yookassa.ru/v3/payments/paid-welcome-fixture"
        shop_reads.append(str(url))
        return httpx.Response(200, json={"id": "paid-welcome-fixture", "status": "succeeded", "paid": True,
                             "amount": {"value": "590.00", "currency": "RUB"}, "metadata": metadata,
                             "payment_method": {"id": "binding-fixture", "saved": True}})

    monkeypatch.setattr(httpx.AsyncClient, "get", provider_get)
    if cfg.platform == "max":
        url = f"/webhook/max-payments/yookassa/{cfg.bid}"
    else:
        url = f"/webhook/payments/yookassa/{cfg.tg_id}"
    event = {"event": "payment.succeeded", "object": {"id": "paid-welcome-fixture"}}
    want(await qa.api.post(url, json=event), 403)

    async with qa.db() as s:
        p = await s.get(ClientPayment, pid)
        assert p.status == "pending" and p.fulfilled_at is None
        assert not (await s.scalars(select(Subscription))).all()

    metadata["telegram_id"] = str(BUYER)
    for _ in range(2):
        want(await qa.api.post(url, json=event))
    assert len(shop_reads) == 3


@pytest.mark.parametrize("platform", ["max", "telegram"])
async def test_fresh_paid_welcome_and_subscription_entry_are_distinct(qa, harness, monkeypatch, platform):
    # The MAX idempotent order path uses a Core INSERT and bypasses the common
    # fixture's ORM before_insert listener. Simulate the PostgreSQL sequence
    # on this SQLite test only; do not mock order creation or webhook handling.
    sequence = count(61000)
    monkeypatch.setattr(ClientPayment.__table__.c.provider_order_number, "default",
                        ColumnDefault(lambda: next(sequence)))
    cfg = await configured(qa, platform)
    click = harness.interact
    assert (await click(cfg, text="/sub")) == [(EMPTY, [])]  # never started
    async with qa.db() as s:
        assert not (await s.scalars(select(Lead))).all()

    [welcome] = await click(cfg, text="/start", seq=2)
    assert HELLO in welcome[0]
    primary = "tariffs" if platform == "max" else "payment"
    assert buttons(welcome) == [("Хочу", primary)]
    [offer] = await click(cfg, click=primary, seq=3)
    assert (OFFER in offer[0]) and ("590" in offer[0])
    assert SUB_BUTTON not in payloads(offer)
    if platform == "max":
        async with qa.db() as s:
            assert not (await s.scalars(select(ClientPayment))).all()  # offer != invoice
        [invoice] = await click(cfg, click=f"buy:{cfg.tariff}", seq=4)
        assert any(str(x).startswith("https://example.test/") for x in payloads(invoice))

    # Explicit command and historical callback cannot grant access before provider confirmation.
    for index, inp in enumerate(({"click": SUB_BUTTON}, {"text": "/sub"}), 5):
        assert (await click(cfg, seq=index, **inp)) == [(EMPTY, [])]
    async with qa.db.begin() as s:
        payment = (await s.scalars(select(ClientPayment))).one()
        assert payment.status == "pending" and not payment.fulfilled_at
        assert not (await s.scalars(select(ChatAccessGrant))).all()
        assert not (await s.scalars(select(Subscription))).all()
        pid = payment.id

    [pending_welcome] = await click(cfg, text="/start", seq=7)
    assert SUB_BUTTON not in payloads(pending_welcome)
    await verified_webhook(qa, cfg, pid, monkeypatch)
    if platform == "telegram":
        assert any(SUB_BUTTON in payloads(m) for m in harness.tg[cfg.tg_id])
    async with qa.db.begin() as s:
        p = await s.get(ClientPayment, pid)
        assert p.status == p.fulfillment_status == "succeeded"
        assert not (await s.scalars(select(ChatAccessGrant))).all()  # link fixture, not a group entitlement
        subscription = (await s.scalars(select(Subscription))).one()
        assert subscription.initial_payment_id == p.id
        assert subscription.status == "active"
        # Paid history survives CRM archive + fresh entry under the same messenger identity.
        lead = await s.get(Lead, p.lead_id)
        lead.is_archived = True

    [paid_welcome] = await click(cfg, text="/start", seq=8)
    assert (SUB_BUTTON in payloads(paid_welcome)) is (platform == "max")
    [paid_card] = await click(cfg, click=SUB_BUTTON, seq=9)
    assert TITLE in paid_card[0]
    cancel = next(x for x in payloads(paid_card) if x and x.startswith("cancel_sub:"))
    assert cancel == f"cancel_sub:{pid}"
    await click(cfg, click=cancel, seq=10)
    [canceled_card] = await click(cfg, text="/sub", seq=11)
    assert f"resume_sub:{pid}" in payloads(canceled_card)
    if platform == "max":
        [canceled_welcome] = await click(cfg, text="/start", seq=12)
        assert SUB_BUTTON in payloads(canceled_welcome)  # paid period is still active
    await click(cfg, click=f"resume_sub:{pid}", seq=13)
    [renewed_card] = await click(cfg, text="/sub", seq=14)
    assert cancel in payloads(renewed_card)
    wrong = await configured(qa, platform)
    [wrong_welcome] = await click(wrong, text="/start", seq=15)
    assert SUB_BUTTON not in payloads(wrong_welcome)
    assert (await click(wrong, text="/sub", seq=16)) == [(EMPTY, [])]
    assert (await click(cfg, user=BUYER+1, text="/sub", seq=17)) == [(EMPTY, [])]


@pytest.mark.parametrize(("status", "expired"), [("failed", False), ("refunded", False), ("succeeded", True)])
async def test_max_welcome_excludes_unavailable_history(qa, harness, status, expired):
    cfg = await configured(qa, "max")
    async with qa.db.begin() as s:
        lead = Lead(bot_id=cfg.bid, telegram_id=BUYER, agreed_to_tos=True)
        s.add(lead)
        await s.flush()
        pid = uuid4()
        s.add(ClientPayment(id=pid, bot_id=cfg.bid, lead_id=lead.id, tariff_id=cfg.tariff,
                            status=status, provider="yookassa", idempotence_key=str(pid), currency="RUB",
                            amount=Decimal("590.00"), paid_at=datetime.now(timezone.utc) - timedelta(days=3) if expired else None,
                            tariff_snapshot={"name": TITLE, "payment_type": "recurring", "recurring_period": "1_day"}))
    [welcome] = await harness.interact(cfg, text="/start")
    assert SUB_BUTTON not in payloads(welcome)
    assert (await harness.interact(cfg, text="/sub", seq=2)) == [(EMPTY, [])]


async def test_max_keeps_explicit_same_label_and_hybrid_manager_after_agreement(qa, harness):
    cfg = await configured(qa, "max", legal=True, cta="Мои подписки", hybrid=True)
    [agreement] = await harness.interact(cfg, text="/start")
    assert "agree" in payloads(agreement) and SUB_BUTTON not in payloads(agreement)
    [welcome] = await harness.interact(cfg, click="agree", seq=2)
    assert buttons(welcome) == [("Мои подписки", "tariffs"),
                                ("Написать менеджеру", "https://example.test/manager")]



@pytest.mark.parametrize("kind", ["expired_active_contract", "verified_unlinked_renewal", "unverified_unlinked_renewal"])
async def test_max_welcome_preserves_existing_payment_management_edges(qa, harness, kind):
    cfg = await configured(qa, "max")
    old_paid_at = datetime.now(timezone.utc) - timedelta(days=3)
    now = datetime.now(timezone.utc)
    pid, sid, attempt_id = uuid4(), uuid4(), uuid4()
    amount = Decimal("590.00")
    old_contract = kind == "expired_active_contract"
    paid_renewal = kind == "verified_unlinked_renewal"
    async with qa.db.begin() as s:
        lead = Lead(bot_id=cfg.bid, telegram_id=BUYER, agreed_to_tos=True, is_archived=True)
        s.add(lead)
        await s.flush()
        snapshot = {"name": TITLE, "payment_type": "recurring", "recurring_period": "1_day"}
        s.add(ClientPayment(id=pid, bot_id=cfg.bid, lead_id=lead.id, tariff_id=cfg.tariff,
                            status="succeeded", provider="yookassa", provider_payment_id="history-verified",
                            idempotence_key=str(pid) if old_contract else f"renewal-{attempt_id}",
                            currency="RUB", amount=amount, paid_at=old_paid_at if old_contract else now,
                            tariff_snapshot=snapshot if old_contract else {**snapshot, "is_recurring_renewal": True}))
        await s.flush()
        s.add(Subscription(id=sid, bot_id=cfg.bid, lead_id=lead.id, tariff_id=cfg.tariff,
                           initial_payment_id=pid if old_contract else None, status="past_due",
                           provider="yookassa", amount=amount, currency="RUB", tariff_snapshot={"auto_renew": True}))
        if not old_contract:
            s.add(PaymentAttempt(id=attempt_id, subscription_id=sid, provider="yookassa",
                                 provider_payment_id="history-verified", idempotency_key=str(attempt_id),
                                 amount=amount, currency="RUB", status="succeeded" if paid_renewal else "failed",
                                 paid_at=now if paid_renewal else None))
    [welcome] = await harness.interact(cfg, text="/start")
    [result] = await harness.interact(cfg, text="/sub", seq=2)
    if old_contract:
        assert SUB_BUTTON in payloads(welcome)
        assert f"cancel_sub:{pid}" in payloads(result)  # cancel ongoing charges even if access lapsed
    elif paid_renewal:
        assert SUB_BUTTON in payloads(welcome)
        assert "Оплата за продление подтверждена" in result[0]
        assert "Не оплачивайте повторно" in result[0] and not payloads(result)
    else:
        assert SUB_BUTTON not in payloads(welcome)
        assert result == (EMPTY, [])


async def test_max_lookup_error_does_not_hide_the_sellers_purchase_cta(qa, harness, monkeypatch):
    cfg = await configured(qa, "max")
    monkeypatch.setattr(max_dialog, "get_unlinked_messenger_renewal", AsyncMock(side_effect=RuntimeError("test only")))
    [welcome] = await harness.interact(cfg, text="/start")
    assert buttons(welcome) == [("Хочу", "tariffs")]
