import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from database.requests.billing_rq import _apply_bot_subscription, _apply_bot_renewal_failure
from services import billing_cards, saas_billing as billing


@pytest.mark.parametrize("renew", [False, True])
def test_checkout_saves_only_with_separate_consent(monkeypatch, renew):
    reserve = AsyncMock(return_value=SimpleNamespace(id=uuid4()))
    send = AsyncMock(return_value={"id": "p", "confirmation": {"confirmation_url": "https://example.org"}})
    monkeypatch.setattr(billing, "_credentials", lambda: ("test", "test"))
    monkeypatch.setattr(billing, "reserve", reserve)
    monkeypatch.setattr(billing, "submit", send)
    monkeypatch.setattr(billing, "set_saas_payment_provider_id", AsyncMock())
    asyncio.run(billing.create_checkout(7, "pro", bot_id=8, receipt_email="a@example.org",
                                       offer_accepted=True, auto_renew=renew))
    payload = send.await_args.args[1]
    assert payload.get("save_payment_method", False) is renew
    assert bool(reserve.await_args.kwargs["recurring_consent_at"]) is renew
    assert payload["receipt"]["customer"]["email"] == "a@example.org"
    assert payload["receipt"]["items"][0]["amount"] == payload["amount"]


@pytest.mark.parametrize("email", ["", None, "a@", "a b@x.org"])
def test_missing_receipt_address(email):
    with pytest.raises(billing.BillingError):
        billing.make_receipt(email, 990, "BotFlow")


def test_retry_schedule_and_stop():
    now = datetime.now(timezone.utc)
    sub = SimpleNamespace(ends_at=now, auto_renew=True, retry_count=0)
    session = SimpleNamespace(scalar=AsyncMock(return_value=sub))
    for attempt, hours in [(1, 24), (2, 72), (3, None)]:
        payment = SimpleNamespace(bot_id=1, attempt=attempt)
        asyncio.run(_apply_bot_renewal_failure(session, payment, now))
        assert sub.next_retry_at == (now + timedelta(hours=hours) if hours else None)
    assert not sub.auto_renew


def test_single_period_does_not_inherit_renewal():
    now = datetime.now(timezone.utc)
    sub = SimpleNamespace(ends_at=None, auto_renew=True)
    session = SimpleNamespace(scalar=AsyncMock(return_value=sub))
    asyncio.run(_apply_bot_subscription(session, 1, 990, now, None))
    assert sub.ends_at == now + timedelta(days=30)
    assert not sub.auto_renew and sub.next_retry_at is None


def test_previous_card_survives_switch():
    user = SimpleNamespace(subscription_payment_method_enc=None, billing_cards=None)
    for name in ("first", "second", "first"):
        billing_cards.add_primary(user, billing_cards.crypto.encrypt(name), name)
    public = billing_cards.card_list(user)
    assert [c["title"] for c in public] == ["first", "second"]
    assert public[0]["primary"] and not public[1]["primary"]
    assert all("token" not in c for c in public)
