"""Offline regression checks for renewal confirmation and subscriber controls."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from database.requests import chat_access_rq, client_payment_rq
from handlers import user_bot
from services import max_dialog, recurring_charge


@pytest.mark.anyio
@pytest.mark.parametrize("provider", ["yookassa", "prodamus"])
async def test_provider_accepted_but_pending_is_not_paid(monkeypatch, provider):
    attempt = SimpleNamespace(id=uuid4())
    sub = SimpleNamespace(
        id=uuid4(), status="active", tariff_snapshot={}, bot=SimpleNamespace(),
        next_charge_at=datetime.now(timezone.utc), provider=provider, retry_count=0,
        amount=Decimal("100"), currency="RUB",
    )
    pending = SimpleNamespace(success=True, status="pending", provider_payment_id="test-id")
    monkeypatch.setattr(recurring_charge, "get_payment_provider", lambda _: SimpleNamespace(
        charge_recurring=AsyncMock(return_value=pending),
    ))
    monkeypatch.setattr(recurring_charge, "create_payment_attempt", AsyncMock(return_value=attempt))
    record = AsyncMock()
    mark_success = AsyncMock()
    mark_fail = AsyncMock()
    monkeypatch.setattr(recurring_charge, "record_pending_attempt", record)
    monkeypatch.setattr(recurring_charge, "mark_payment_attempt_success", mark_success)
    monkeypatch.setattr(recurring_charge, "mark_payment_attempt_failed", mark_fail)

    success, message = await recurring_charge.execute_recurring_charge(sub)
    assert not success and message
    record.assert_awaited_once_with(attempt.id, "test-id")
    mark_success.assert_not_awaited()
    mark_fail.assert_not_awaited()


@pytest.mark.anyio
async def test_day_two_card_targets_original_purchase_on_both_platforms(monkeypatch):
    now = datetime.now(timezone.utc)
    snapshot = {"payment_type": "recurring", "recurring_period": "1_day", "auto_renew": False}
    root = SimpleNamespace(id=uuid4(), tariff_id="vip", amount=100, tariff_snapshot=snapshot,
                           paid_at=now-timedelta(days=1, hours=1))
    paid_again = SimpleNamespace(id=uuid4(), tariff_id="vip", amount=100, paid_at=now,
                                 tariff_snapshot=dict(snapshot, is_recurring_renewal=True,
                                                      initial_subscription_payment_id=str(root.id)))
    monkeypatch.setattr(client_payment_rq, "get_lead_subscriptions",
                        AsyncMock(return_value=[paid_again, root]))
    monkeypatch.setattr(chat_access_rq, "get_chat_access_grant_for_payment", AsyncMock(return_value=None))
    bot, lead = SimpleNamespace(id=1), SimpleNamespace(id=42)

    text, keyboard = await user_bot._render_lead_subscription_card(bot_config=bot, lead=lead)
    assert keyboard.inline_keyboard[0][0].callback_data == f"resume_sub:{root.id}"
    assert (now + timedelta(days=1)).strftime("%d.%m.%Y") in text

    send = AsyncMock()
    await max_dialog._show_subscriptions(send, bot, lead, "my_subscriptions")
    assert send.await_args.args[1][0][0]["payload"] == f"resume_sub:{root.id}"


@pytest.mark.anyio
async def test_pending_attempt_blocks_second_charge_even_if_called_directly(monkeypatch):
    from database.requests import subscription_rq

    class LockedSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def get(self, model, key, *, with_for_update):
            assert with_for_update
            return SimpleNamespace(
                status="active", tariff_snapshot={}, provider="yookassa",
                amount=Decimal("100"), currency="RUB",
                next_charge_at=datetime.now(timezone.utc)-timedelta(days=1),
            )

        async def scalar(self, query):
            return uuid4()  # a live pending attempt exists under the subscriber lock

    monkeypatch.setattr(subscription_rq, "async_session", LockedSession)
    with pytest.raises(ValueError, match="подтверждения"):
        await subscription_rq.create_payment_attempt(uuid4(), "yookassa", Decimal("100"), "RUB", "test")


@pytest.mark.anyio
async def test_yookassa_recurring_cancellation_is_verified(monkeypatch):
    from services.payment_webhook import _verify_yookassa

    subscription_id, attempt_id = uuid4(), uuid4()
    details = {
        "id": "test-provider-id", "status": "canceled", "paid": False,
        "amount": {"value": "100", "currency": "RUB"},
        "metadata": {"bot_id": "4", "subscription_id": str(subscription_id),
                     "attempt_id": str(attempt_id)},
    }
    monkeypatch.setattr("httpx.AsyncClient.get", AsyncMock(return_value=SimpleNamespace(
        status_code=200, json=lambda: details,
    )))
    result = await _verify_yookassa(
        SimpleNamespace(id=4), {"shop_id": "test", "secret_key": "test"},
        {"event": "payment.canceled", "object": {"id": "test-provider-id"}},
    )
    assert result.recurring_status == "canceled"
    assert result.attempt_id == attempt_id
    assert result.subscription_id == subscription_id


@pytest.mark.anyio
@pytest.mark.parametrize("http_status", [408, 409, 429, 502])
async def test_yookassa_unknown_http_result_remains_pending(monkeypatch, http_status):
    from services.payment_providers.yookassa import YooKassaProvider

    bot = SimpleNamespace(id=1, payment_credentials={"shop_id": "test", "secret_key": "test"},
                          payment_credentials_enc=None)
    sub = SimpleNamespace(id=uuid4(), bot_id=1, user_id=1, provider_payment_method_id="test",
                          tariff_snapshot={})
    attempt = SimpleNamespace(id=uuid4(), idempotency_key="test-key", amount=Decimal("100"), currency="RUB")
    mock_post = AsyncMock(return_value=SimpleNamespace(
        status_code=http_status, text='{"code":"custom"}', json=lambda: {"code": "custom"},
    ))
    monkeypatch.setattr("httpx.AsyncClient.post", mock_post)
    state = await YooKassaProvider().charge_recurring(bot, sub, attempt)
    assert state.status == "pending" and not state.success
    mock_post.assert_awaited_once()


@pytest.mark.anyio
async def test_yookassa_receipt_fallback_timeout_remains_pending(monkeypatch):
    from services.payment_providers.yookassa import YooKassaProvider
    import httpx

    bot = SimpleNamespace(id=1, payment_credentials={"shop_id": "test", "secret_key": "test"},
                          payment_credentials_enc=None)
    sub = SimpleNamespace(id=uuid4(), bot_id=1, user_id=1, provider_payment_method_id="test",
                          tariff_snapshot={})
    attempt = SimpleNamespace(id=uuid4(), idempotency_key="test-key", amount=Decimal("100"), currency="RUB")
    mock_post = AsyncMock(side_effect=[
        SimpleNamespace(status_code=400, text="receipt_should_be_absent"),
        httpx.ReadTimeout("response not received"),
    ])
    monkeypatch.setattr("httpx.AsyncClient.post", mock_post)
    state = await YooKassaProvider().charge_recurring(bot, sub, attempt)
    assert state.status == "pending" and not state.success
    assert mock_post.await_count == 2  # initial definitively rejected, fallback uncertain


@pytest.mark.anyio
@pytest.mark.parametrize(("status", "renew", "future", "manual"), [
    ("canceled", False, False, False),
    ("canceled", True, False, True),
    ("active", False, False, True),
    ("active", True, True, False),
    ("past_due", True, True, True),
])
async def test_reservation_rechecks_consent_and_cycle_under_lock(monkeypatch, status, renew, future, manual):
    from database.requests import subscription_rq

    before = datetime.now(timezone.utc)-timedelta(minutes=1)
    after = before+timedelta(days=1)

    class LockedSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def get(self, model, key, *, with_for_update):
            assert with_for_update
            return SimpleNamespace(
                status=status, tariff_snapshot={"auto_renew": renew}, provider="yookassa",
                amount=Decimal("100"), currency="RUB", retry_count=0,
                next_charge_at=after if future else before,
            )

    monkeypatch.setattr(subscription_rq, "async_session", LockedSession)
    with pytest.raises(ValueError):
        await subscription_rq.create_payment_attempt(
            uuid4(), "yookassa", Decimal("100"), "RUB", "test",
            manual=manual, expected_next_charge_at=before, expected_retry_count=0,
        )


@pytest.mark.anyio
async def test_subscriber_cards_read_latest_admin_cancellation(monkeypatch):
    payment = SimpleNamespace(id=uuid4(), tariff_snapshot={
        "payment_type": "recurring", "auto_renew": True,
    })

    class ReadSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def scalars(self, _):
            return SimpleNamespace(all=lambda: [payment])

        async def execute(self, _):
            return SimpleNamespace(all=lambda: [(payment.id, "canceled", {"auto_renew": False})])

    monkeypatch.setattr(client_payment_rq, "async_session", ReadSession)
    cards = await client_payment_rq.get_lead_subscriptions(1, 2)
    assert cards[0].tariff_snapshot["auto_renew"] is False
