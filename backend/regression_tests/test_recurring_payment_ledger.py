"""Regression checks for recurring-payment history and YooKassa notifications."""

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from database.models import ClientPayment, PaymentAttempt
from database.requests.subscription_rq import mark_payment_attempt_success
from services.payment_webhook import _verify_yookassa
from services.payment_fulfillment import _notify_owner


@pytest.mark.anyio
@pytest.mark.parametrize("subscription_status", ["past_due", "terminated"])
async def test_successful_recurring_attempt_creates_idempotent_payment_record(monkeypatch, subscription_status):
    attempt_id = uuid.uuid4()
    subscription_id = uuid.uuid4()
    attempt = SimpleNamespace(
        id=attempt_id,
        subscription_id=subscription_id,
        provider="yookassa",
        provider_payment_id=None,
        amount=Decimal("1.00"),
        currency="RUB",
        status="pending",
        paid_at=datetime(2026, 12, 2, 1, 2, 31, tzinfo=timezone.utc),
    )
    subscription = SimpleNamespace(
        id=subscription_id,
        bot_id=34,
        lead_id=252,
        tariff_id="tariff-1",
        tariff_snapshot={"name": "Вип", "payment_type": "recurring", "recurring_period": "1_day"},
        provider="yookassa",
        last_charge_at=None,
        next_charge_at=None if subscription_status == "terminated" else datetime.now(timezone.utc),
        retry_count=1,
        status=subscription_status,
        last_error="old error",
    )

    class FakeSession:
        def __init__(self):
            self.ledger = None
            self.scalar_calls = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def scalar(self, query):
            self.scalar_calls += 1
            if self.scalar_calls in (1, 3):
                return attempt
            return self.ledger

        async def get(self, model, key, *, with_for_update=False):
            return attempt if model is PaymentAttempt else subscription

        def add(self, row):
            self.ledger = row

        async def flush(self):
            pass

        async def commit(self):
            pass

        async def refresh(self, row):
            pass

    fake_session = FakeSession()
    monkeypatch.setattr("database.requests.subscription_rq.async_session", lambda: fake_session)

    _, _, payment = await mark_payment_attempt_success(
        attempt_id,
        "yk-payment-1",
        expected_subscription_id=subscription_id,
        expected_bot_id=34,
        expected_amount=Decimal("1.00"),
        expected_currency="RUB",
    )
    first_next_charge = subscription.next_charge_at
    if subscription_status == "terminated":
        assert subscription.status == "terminated"
        assert first_next_charge is None

    assert isinstance(payment, ClientPayment)
    assert payment.status == "succeeded"
    assert payment.owner_notification_status == "pending"
    assert payment.fulfillment_status == "succeeded"
    assert payment.idempotence_key == f"renewal-{attempt_id}"
    assert payment.provider_payment_id == "yk-payment-1"
    assert payment.paid_at == attempt.paid_at
    assert payment.created_at == attempt.paid_at

    # A duplicate webhook must not advance the subscription period twice.
    await mark_payment_attempt_success(
        attempt_id,
        "yk-payment-1",
        expected_subscription_id=subscription_id,
        expected_bot_id=34,
        expected_amount=Decimal("1.00"),
        expected_currency="RUB",
    )
    assert subscription.next_charge_at == first_next_charge


@pytest.mark.anyio
async def test_yookassa_recurring_webhook_accepts_attempt_metadata():
    subscription_id = uuid.uuid4()
    attempt_id = uuid.uuid4()
    provider_payment_id = "yk-renewal-payment"
    response = MagicMock(status_code=200)
    response.json.return_value = {
        "id": provider_payment_id,
        "status": "succeeded",
        "paid": True,
        "amount": {"value": "1.00", "currency": "RUB"},
        "metadata": {
            "bot_id": "34",
            "telegram_id": "7469479410",
            "subscription_id": str(subscription_id),
            "attempt_id": str(attempt_id),
        },
    }

    with patch("httpx.AsyncClient.get", AsyncMock(return_value=response)):
        payment = await _verify_yookassa(
            SimpleNamespace(id=34),
            {"shop_id": "shop", "secret_key": "secret"},
            {"event": "payment.succeeded", "object": {"id": provider_payment_id}},
        )

    assert payment.client_payment_id is None
    assert payment.subscription_id == subscription_id
    assert payment.attempt_id == attempt_id
    assert payment.amount == Decimal("1.00")


@pytest.mark.anyio
async def test_owner_notification_closes_only_its_owned_telegram_session(monkeypatch):
    session = SimpleNamespace(close=AsyncMock())
    telegram_bot = SimpleNamespace(
        session=session,
        send_message=AsyncMock(),
    )
    monkeypatch.setattr("services.payment_fulfillment.MAIN_BOT_TOKEN", "test-token")
    monkeypatch.setattr(
        "services.payment_fulfillment.get_bot_by_id",
        AsyncMock(return_value=SimpleNamespace(
            owner=SimpleNamespace(telegram_id=9), display_name="Demo", platform="telegram",
        )),
    )
    monkeypatch.setattr("services.payment_fulfillment.Bot", lambda **kwargs: telegram_bot)

    payment = SimpleNamespace(
        bot_id=34,
        lead=SimpleNamespace(first_name="Lead", username="lead", telegram_id=123),
        tariff_snapshot={"name": "Вип"},
        amount=Decimal("1.00"),
        currency="RUB",
        provider="yookassa",
        fulfillment_status="pending",
    )
    await _notify_owner(payment, http_session=None)

    telegram_bot.send_message.assert_awaited_once()
    session.close.assert_awaited_once()
