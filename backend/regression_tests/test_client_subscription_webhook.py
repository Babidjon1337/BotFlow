from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from services.payment_webhook import VerifiedPayment


@pytest.mark.anyio
async def test_initial_yookassa_webhook_registers_saved_method(monkeypatch):
    import main
    from database.requests import subscription_rq
    from services import payment_webhook

    bot = SimpleNamespace(id=40)
    payment = SimpleNamespace(
        id=uuid4(), lead_id=1,
        tariff_snapshot={"paymentType": "recurring", "recurringPeriod": "1_day"},
    )
    verified = VerifiedPayment(
        provider="yookassa", payment_id="payment", telegram_id=1,
        client_payment_id=payment.id, amount=Decimal("590.00"), currency="RUB",
        payment_method_id="saved-method", payment_method_saved=True,
    )
    request = SimpleNamespace(
        json=AsyncMock(return_value={}), headers={}, query_params={},
        app=SimpleNamespace(state=SimpleNamespace(session=None)),
    )
    register = AsyncMock()
    fulfill = AsyncMock(return_value={"access_delivered": True, "owner_notified": True})
    monkeypatch.setattr(main, "get_bot_by_tg_id", AsyncMock(return_value=bot))
    monkeypatch.setattr(main, "verify_payment_notification", AsyncMock(return_value=verified))
    monkeypatch.setattr(main, "mark_client_payment_succeeded", AsyncMock(return_value=(payment, True)))
    monkeypatch.setattr(main, "process_client_payment_fulfillment", fulfill)
    monkeypatch.setattr(subscription_rq, "create_subscription_from_payment", register)
    monkeypatch.setattr(payment_webhook, "extend_subscription_access", AsyncMock())

    response = await main.universal_payment_webhook("yookassa", request, tg_bot_id=1)

    assert response.status_code == 200
    register.assert_awaited_once_with(payment=payment, binding_id="saved-method", subscription_id=None)
    fulfill.assert_awaited_once_with(payment.id, None)
