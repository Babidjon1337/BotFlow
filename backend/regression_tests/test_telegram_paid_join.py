from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from database.requests import chat_access_rq
from services.chat_access import _is_chat_member


@pytest.mark.anyio
@pytest.mark.parametrize("eligible", [True, False])
async def test_paid_join_checks_current_entitlement(monkeypatch, eligible):
    now = datetime.now(timezone.utc)
    grant = SimpleNamespace(
        id=1, client_payment_id=2, lead_id=3, status="issued",
        expires_at=now + timedelta(minutes=5) if eligible else now - timedelta(minutes=5),
    )
    payment = SimpleNamespace(bot_id=4, lead_id=3, status="succeeded", tariff_snapshot={})
    lead = SimpleNamespace(id=3, bot_id=4, telegram_id=5)
    db = AsyncMock()
    db.scalar.return_value = grant
    db.get.side_effect = [payment, lead, grant]
    ctx = MagicMock()
    ctx.__aenter__.return_value = db
    monkeypatch.setattr(chat_access_rq, "async_session", lambda: ctx)
    approve = AsyncMock()

    handled, result = await chat_access_rq.process_paid_chat_join_request(
        bot_id=4, chat_id="-10", invite_link="test-reference", user_id=5, approve=approve,
    )

    assert handled
    assert (result is grant) is eligible
    assert approve.await_count == int(eligible)
    assert db.commit.await_count == int(eligible)
    assert grant.status == ("active" if eligible else "issued")


@pytest.mark.parametrize("status,expected", [("member", True), ("left", False), ("kicked", False)])
def test_removal_postcheck_recognizes_status(status, expected):
    assert _is_chat_member(SimpleNamespace(status=status)) is expected



@pytest.mark.anyio
@pytest.mark.parametrize("protected,bad_link", [(False, False), (True, False), (False, True)])
async def test_expiry_verifies_removal_without_dropping_failed_link(monkeypatch, protected, bad_link):
    from database import models
    from services.chat_access import ChatAccessError, expire_telegram_chat_grant

    grant = SimpleNamespace(
        id=1, client_payment_id=2, lead_id=3, bot_id=4, status="active",
        chat_id="-10", invite_link="test-reference",
        expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
    )
    db = AsyncMock()
    db.get.side_effect = [None, SimpleNamespace(telegram_id=5), grant]
    db.scalar.return_value = 10 if protected else None
    ctx = MagicMock()
    ctx.__aenter__.return_value = db
    monkeypatch.setattr(models, "async_session", lambda: ctx)
    bot = AsyncMock()
    bot.get_chat_member.side_effect = [
        SimpleNamespace(status="member"), SimpleNamespace(status="kicked"),
    ]
    if bad_link:
        bot.revoke_chat_invite_link.side_effect = RuntimeError("Unavailable link endpoint")
    if bad_link:
        with pytest.raises(ChatAccessError):
            await expire_telegram_chat_grant(bot, grant)
    else:
        await expire_telegram_chat_grant(bot, grant)
    assert bot.ban_chat_member.await_count == int(not protected)
    assert grant.status == ("active" if bad_link else "expired")



@pytest.mark.anyio
@pytest.mark.parametrize("period", ["recurring", "one_time"])
async def test_refresh_reuses_paid_grant_and_sets_expiry(monkeypatch, period):
    from database import models
    from services.chat_access import refresh_telegram_subscription_invites

    payment = SimpleNamespace(
        id=2, lead_id=3, bot_id=4, status="succeeded", tariff_snapshot={"payment_type": period},
    )
    lead = SimpleNamespace(id=3, bot_id=4, telegram_id=5)
    now = datetime.now(timezone.utc)
    limit = now + timedelta(minutes=5) if period == "recurring" else None
    grant = SimpleNamespace(
        chat_id="-10", invite_link="old-test-reference", status="active",
        expires_at=limit, joined_at=None,
    )
    db = AsyncMock()
    db.get.side_effect = [payment, lead]
    db.scalars.return_value = SimpleNamespace(all=lambda: [grant])
    ctx = MagicMock()
    ctx.__aenter__.return_value = db
    monkeypatch.setattr(models, "async_session", lambda: ctx)
    bot = AsyncMock()
    bot.get_chat_member.return_value = SimpleNamespace(status="left")
    bot.create_chat_invite_link.return_value = SimpleNamespace(invite_link="new-test-reference")

    links = await refresh_telegram_subscription_invites(bot, bot_id=4, user_id=5, payment_id=2)

    assert links == ["new-test-reference"]
    assert bot.create_chat_invite_link.call_args.kwargs["creates_join_request"] is True
    invite_end = bot.create_chat_invite_link.call_args.kwargs["expire_date"]
    assert invite_end == limit if limit else now < invite_end <= datetime.now(timezone.utc) + timedelta(minutes=30)
    assert grant.invite_link == "new-test-reference" and grant.status == "issued"
    db.commit.assert_awaited_once()
