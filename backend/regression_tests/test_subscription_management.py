from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from database.models import ClientPayment
from database.requests.client_payment_rq import resume_client_payment_subscription
from services.subscription_access import revoke_subscription_chat_access


@pytest.mark.anyio
async def test_resume_restores_missing_subscription_from_verified_method(monkeypatch):
    paid_at = datetime.now(timezone.utc) - timedelta(hours=1)
    payment = ClientPayment(
        id=uuid4(), status="succeeded", provider="yookassa", tariff_id="vip",
        paid_at=paid_at, amount=Decimal("590.00"), currency="RUB",
        tariff_snapshot={"paymentType": "recurring", "recurringPeriod": "1_day", "auto_renew": False},
    )
    session = MagicMock()
    session.__aenter__.return_value = session
    session.scalar = AsyncMock(side_effect=[payment, None])
    session.get = AsyncMock(return_value=SimpleNamespace(telegram_id=9))
    session.commit = AsyncMock()
    session.refresh = AsyncMock()
    monkeypatch.setattr("database.requests.client_payment_rq.async_session", lambda: session)

    await resume_client_payment_subscription(payment.id, 2, 1, verified_method_id="saved")

    subscription = session.add.call_args.args[0]
    assert subscription.provider_payment_method_id == "saved"
    assert subscription.next_charge_at == paid_at + timedelta(days=1)
    assert subscription.tariff_snapshot["auto_renew"] is True
    assert payment.status == "succeeded"


@pytest.mark.anyio
async def test_revoke_invites_preserves_membership_covered_by_another_purchase(monkeypatch):
    bot = SimpleNamespace(revoke_chat_invite_link=AsyncMock(), ban_chat_member=AsyncMock())
    monkeypatch.setattr("services.subscription_access.Bot", MagicMock(return_value=bot))
    monkeypatch.setattr("services.subscription_access.crypto.decrypt", lambda _: "token")
    mark_revoked = AsyncMock()
    monkeypatch.setattr("services.subscription_access.mark_chat_access_grant_revoked", mark_revoked)
    grants = [
        SimpleNamespace(id=1, chat_id="-1001", invite_link="invite1"),
        SimpleNamespace(id=2, chat_id="-1002", invite_link="invite2"),
    ]

    assert await revoke_subscription_chat_access(b"token", 9, grants, {"-1002"}, object()) == (1, 0)
    assert bot.revoke_chat_invite_link.await_count == 2
    bot.ban_chat_member.assert_awaited_once()
    assert bot.ban_chat_member.call_args.kwargs["chat_id"] == -1001
    assert mark_revoked.await_count == 2
