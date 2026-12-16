from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from services import recurring_charge


@pytest.mark.anyio
@pytest.mark.parametrize("final", [False, True])
async def test_failed_renewal_uses_provider_state_and_real_scheduled_retry(monkeypatch, final):
    import aiogram

    buyer = AsyncMock()
    monkeypatch.setattr(aiogram, "Bot", lambda **kw: buyer)
    monkeypatch.setattr(recurring_charge.crypto, "decrypt", lambda _: "fake")
    sub = SimpleNamespace(
        id=uuid4(), status="active", tariff_snapshot={"name": "Клуб"},
        bot=SimpleNamespace(bot_token_enc="test"), next_charge_at=datetime(2026, 12, 16, tzinfo=timezone.utc),
        provider="yookassa", retry_count=1, amount=Decimal("100"), currency="RUB", user_id=42,
    )
    monkeypatch.setattr(recurring_charge, "get_payment_provider", lambda _: SimpleNamespace(
        charge_recurring=AsyncMock(return_value=SimpleNamespace(
            status="failed", success=False, error_code="decline", error_message="generic error",
        )),
    ))
    monkeypatch.setattr(recurring_charge, "create_payment_attempt", AsyncMock(return_value=SimpleNamespace(id=uuid4())))
    monkeypatch.setattr(recurring_charge, "mark_payment_attempt_failed", AsyncMock(return_value=(
        None, SimpleNamespace(
            status="failed" if final else "past_due",
            next_charge_at=datetime(2026, 12, 18, 14, 30, tzinfo=timezone.utc),
        ),
    )))

    success, _ = await recurring_charge.execute_recurring_charge(sub)

    assert not success
    text = buyer.send_message.await_args.kwargs["text"]
    assert "Доступ" not in text and "приостановлен" not in text
    assert "отклонено банком" not in text and "завтра" not in text
    assert "/sub" in text
    assert ("18.12.2026 14:30 UTC" in text) == (not final)
