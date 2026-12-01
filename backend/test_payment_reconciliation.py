from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import uuid

import pytest


@pytest.mark.anyio
async def test_reconciles_verified_yookassa_payment_into_subscription_and_access():
    from services.payment_reconciliation import reconcile_yookassa_client_payment
    from services.payment_webhook import VerifiedPayment

    payment_id = uuid.uuid4()
    payment = SimpleNamespace(
        id=payment_id,
        bot_id=22,
        lead_id=252,
        provider="yookassa",
        provider_payment_id="provider-payment-1",
        status="pending",
        amount=Decimal("1.00"),
        currency="RUB",
        tariff_snapshot={"payment_type": "recurring"},
        bot=SimpleNamespace(id=22),
    )
    verified = VerifiedPayment(
        provider="yookassa",
        payment_id="provider-payment-1",
        telegram_id=7469479410,
        client_payment_id=payment_id,
        amount=Decimal("1.00"),
        currency="RUB",
        payment_method_id="saved-method-1",
        payment_method_saved=True,
    )

    with patch("services.payment_reconciliation.get_client_payment", AsyncMock(return_value=payment)), \
         patch("services.payment_reconciliation.verify_payment_notification", AsyncMock(return_value=verified)) as verify, \
         patch("services.payment_reconciliation.mark_client_payment_succeeded", AsyncMock(return_value=(payment, True))) as mark_paid, \
         patch("services.payment_reconciliation.process_client_payment_fulfillment", AsyncMock(return_value={"access_delivered": True, "owner_notified": True})) as fulfill, \
         patch("services.payment_reconciliation.create_subscription_from_payment", AsyncMock()) as create_subscription, \
         patch("services.payment_reconciliation.extend_subscription_access", AsyncMock()) as extend_access:
        result = await reconcile_yookassa_client_payment(payment_id, http_session="session")

    assert result is True
    verify.assert_awaited_once()
    mark_paid.assert_awaited_once_with(
        payment_id=payment_id,
        bot_id=22,
        provider="yookassa",
        provider_payment_id="provider-payment-1",
        amount=Decimal("1.00"),
        currency="RUB",
        telegram_id=7469479410,
    )
    fulfill.assert_awaited_once_with(payment_id, "session")
    create_subscription.assert_awaited_once_with(
        payment=payment,
        binding_id="saved-method-1",
        subscription_id=None,
    )
    extend_access.assert_awaited_once_with(payment_id)


@pytest.mark.anyio
async def test_does_not_fulfill_unpaid_yookassa_payment():
    from services.payment_reconciliation import reconcile_yookassa_client_payment
    from services.payment_webhook import PaymentWebhookError

    payment = SimpleNamespace(
        id=uuid.uuid4(),
        provider="yookassa",
        provider_payment_id="provider-payment-pending",
        status="pending",
        bot=SimpleNamespace(id=22),
    )
    with patch("services.payment_reconciliation.get_client_payment", AsyncMock(return_value=payment)), \
         patch("services.payment_reconciliation.verify_payment_notification", AsyncMock(side_effect=PaymentWebhookError("not succeeded"))), \
         patch("services.payment_reconciliation.mark_client_payment_succeeded", AsyncMock()) as mark_paid, \
         patch("services.payment_reconciliation.process_client_payment_fulfillment", AsyncMock()) as fulfill:
        result = await reconcile_yookassa_client_payment(payment.id)

    assert result is False
    mark_paid.assert_not_awaited()
    fulfill.assert_not_awaited()


@pytest.mark.anyio
async def test_checkout_retry_does_not_create_another_payment_after_success():
    from api_router import CheckoutPayRequest, submit_checkout_payment

    payment_id = uuid.uuid4()
    payment = SimpleNamespace(
        id=payment_id,
        bot_id=22,
        lead_id=252,
        bot=SimpleNamespace(id=22, username="test_bot"),
        lead=SimpleNamespace(telegram_id=7469479410),
        provider="yookassa",
        provider_payment_id="provider-payment-1",
        amount=Decimal("1.00"),
        status="pending",
        tariff_snapshot={"name": "Тестовая подписка"},
    )
    with patch("database.requests.client_payment_rq.get_client_payment", AsyncMock(return_value=payment)), \
         patch("database.requests.user_rq.update_lead_email", AsyncMock()), \
         patch("services.payment_reconciliation.reconcile_yookassa_client_payment", AsyncMock(return_value=True)) as reconcile, \
         patch("services.payment_link.generate_payment_link", AsyncMock()) as create_link:
        result = await submit_checkout_payment(
            str(payment_id), CheckoutPayRequest(email="buyer@test.ru")
        )

    assert result["status"] == "already_paid"
    reconcile.assert_awaited_once_with(payment_id)
    create_link.assert_not_awaited()


@pytest.mark.anyio
async def test_checkout_retry_reuses_existing_confirmation_url():
    from api_router import CheckoutPayRequest, submit_checkout_payment

    payment_id = uuid.uuid4()
    payment = SimpleNamespace(
        id=payment_id,
        bot_id=22,
        lead_id=252,
        bot=SimpleNamespace(id=22, username="test_bot"),
        lead=SimpleNamespace(telegram_id=7469479410),
        provider="yookassa",
        provider_payment_id="provider-payment-pending",
        amount=Decimal("1.00"),
        status="pending",
        tariff_snapshot={"name": "Тестовая подписка"},
    )
    provider_status = SimpleNamespace(
        raw_response={
            "confirmation": {
                "confirmation_url": "https://yookassa.ru/checkout/existing"
            }
        }
    )
    with patch("database.requests.client_payment_rq.get_client_payment", AsyncMock(return_value=payment)), \
         patch("database.requests.user_rq.update_lead_email", AsyncMock()), \
         patch("services.payment_reconciliation.reconcile_yookassa_client_payment", AsyncMock(return_value=False)), \
         patch("services.payment_providers.yookassa.YooKassaProvider.check_payment_status", AsyncMock(return_value=provider_status)), \
         patch("services.payment_link.generate_payment_link", AsyncMock()) as create_link:
        result = await submit_checkout_payment(
            str(payment_id), CheckoutPayRequest(email="buyer@test.ru")
        )

    assert result["confirmation_url"] == "https://yookassa.ru/checkout/existing"
    create_link.assert_not_awaited()
