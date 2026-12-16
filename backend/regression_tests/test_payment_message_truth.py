from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from services import chat_access, max_access, payment_fulfillment


@pytest.fixture
def checkout(monkeypatch):
    from database.requests import bot_rq
    from services import payment_link
    import aiogram

    buyer = AsyncMock()
    owner = AsyncMock()
    config = SimpleNamespace(
        id=1, tg_bot_id=321, bot_token_enc="test-token", display_name="<Магазин>",
        owner=SimpleNamespace(telegram_id=101),
        funnel_schema={"nodes": [{"id": "success", "content": "Переход из старого сценария"}]},
        platform="telegram",
    )
    payment = SimpleNamespace(
        id=uuid4(), bot_id=config.id, bot=config, tariff_id=None, status="succeeded",
        tariff_snapshot={"name": "Клуб", "hasDelivery": True}, provider="yookassa",
        amount=Decimal("1270.50"), currency="RUB", fulfillment_status="pending",
        fulfillment_attempts=0, lead=SimpleNamespace(telegram_id=202, first_name="Аня", username="anna"),
    )
    grants = AsyncMock(return_value=[])
    monkeypatch.setattr(payment_fulfillment, "get_chat_access_grants_for_payment", grants)

    async def claim_buyer(*_):
        if payment.fulfillment_status == "succeeded":
            return None
        payment.fulfillment_attempts += 1
        payment.fulfillment_status = "processing"
        return payment

    async def success(*_):
        payment.fulfillment_status = "succeeded"

    async def fail(*_):
        payment.fulfillment_status = "retry"

    monkeypatch.setattr(aiogram, "Bot", lambda **kw: buyer)
    monkeypatch.setattr(payment_fulfillment, "Bot", lambda **kw: owner)
    monkeypatch.setattr(payment_fulfillment, "MAIN_BOT_TOKEN", "test-token")
    monkeypatch.setattr(payment_link.crypto, "decrypt", lambda _: "test-token")
    monkeypatch.setattr(bot_rq, "get_bot_by_tg_id", AsyncMock(return_value=config))
    monkeypatch.setattr(payment_fulfillment, "get_bot_by_id", AsyncMock(return_value=config))
    monkeypatch.setattr(payment_fulfillment, "get_client_payment", AsyncMock(return_value=payment))
    monkeypatch.setattr(payment_fulfillment, "claim_client_payment_fulfillment", claim_buyer)
    monkeypatch.setattr(payment_fulfillment, "mark_client_payment_fulfilled", success)
    monkeypatch.setattr(payment_fulfillment, "mark_client_payment_fulfillment_failed", fail)
    monkeypatch.setattr(payment_fulfillment, "claim_owner_payment_notification", AsyncMock(side_effect=[payment, None]))
    monkeypatch.setattr(payment_fulfillment, "mark_owner_payment_notification_sent", AsyncMock())
    monkeypatch.setattr(payment_fulfillment, "mark_owner_payment_notification_failed", AsyncMock())
    return payment, buyer, owner, grants


@pytest.mark.anyio
@pytest.mark.parametrize("failure", ["permissions", "partial", "empty", "empty_snapshot", "legacy", "blank_text", "broken_file"])
async def test_payment_and_pending_delivery_remain_separate_without_repeat_notices(monkeypatch, checkout, failure):
    payment, buyer, owner, _ = checkout
    if failure in ("permissions", "partial"):
        payment.tariff_snapshot["deliverables"] = [
            {"type": "group", "chatId": "-1001"}, {"type": "channel", "chatId": "-1002"},
        ]
        invite = AsyncMock()
        if failure == "permissions":
            invite.side_effect = chat_access.ChatAccessError("diagnostic not for the customer")
        else:
            invite.return_value = {"-1001": "https://t.me/+example"}
        monkeypatch.setattr(chat_access, "issue_paid_chat_invites_map", invite)
    elif failure == "empty_snapshot":
        payment.tariff_snapshot = {}
    elif failure == "legacy":
        payment.bot.funnel_schema = {"nodes": {"success": {"content": "Переход из старого сценария"}}}
    elif failure == "blank_text":
        payment.tariff_snapshot["deliverables"] = [{"type": "text", "content": " "}]
    elif failure == "broken_file":
        payment.tariff_snapshot["deliverables"] = [{"type": "file", "filePath": "test-existing-file-id"}]
        buyer.send_document.side_effect = RuntimeError("Telegram did not send the file")

    await payment_fulfillment.process_client_payment_fulfillment(payment.id, None)
    await payment_fulfillment.process_client_payment_fulfillment(payment.id, None)

    assert payment.fulfillment_status == "retry"
    buyer.send_message.assert_awaited_once()
    buyer_text = buyer.send_message.await_args.kwargs["text"]
    assert "Оплата подтверждена" in buyer_text
    assert "Не оплачивайте повторно" in buyer_text
    assert "активирован" not in buyer_text
    assert "Переход из старого сценария" not in buyer_text
    assert "diagnostic" not in buyer_text
    owner.send_message.assert_awaited_once()
    receipt = owner.send_message.await_args.args[1]
    assert "Заказ оплачен" in receipt and "1 270,50 ₽" in receipt
    assert "Выдача пока не подтверждена" in receipt
    assert "&lt;Магазин&gt;" in receipt
    assert "diagnostic" not in receipt


@pytest.mark.anyio
@pytest.mark.parametrize("grant_status", ["issued", "active"])
async def test_telegram_invitation_receipt_does_not_claim_membership(monkeypatch, checkout, grant_status):
    payment, buyer, owner, grants = checkout
    payment.tariff_snapshot["deliverables"] = [{"type": "group", "chatId": "-1001"}]
    monkeypatch.setattr(chat_access, "issue_paid_chat_invites_map",
                        AsyncMock(return_value={"-1001": "https://t.me/+example"}))
    grants.return_value = [SimpleNamespace(status=grant_status, chat_id="-1001")]

    result = await payment_fulfillment.process_client_payment_fulfillment(payment.id, None)

    assert result == {"access_delivered": True, "owner_notified": True}
    buyer_text = buyer.send_message.await_args.kwargs["text"]
    assert "Подайте заявку с аккаунта покупателя" in buyer_text
    assert "активирован" not in buyer_text
    receipt = owner.send_message.await_args.args[1]
    assert "Приглашение отправлено" in receipt
    assert ("Вступление ещё не подтверждено" in receipt) == (grant_status == "issued")


@pytest.mark.anyio
async def test_max_owner_receipt_only_confirms_verified_membership(monkeypatch, checkout):
    payment, _, owner, grants = checkout
    payment.bot.platform = "max"
    payment.tariff_snapshot["deliverables"] = [{"type": "group", "chatId": "-1001"}]
    api = AsyncMock()
    verify = AsyncMock()
    grant = AsyncMock()
    grants.return_value = [SimpleNamespace(status="active", chat_id="-1001")]
    monkeypatch.setattr(max_access, "max_client", AsyncMock(return_value=api))
    monkeypatch.setattr(max_access, "verify_groups", verify)
    monkeypatch.setattr(max_access, "_grant_group", grant)

    await payment_fulfillment.process_client_payment_fulfillment(payment.id, None)

    verify.assert_awaited_once()
    grant.assert_awaited_once()
    assert "Участие в группе подтверждено" in api.send_message.await_args.args[1]
    assert "MAX подтвердил участие в группе" in owner.send_message.await_args.args[1]


@pytest.mark.anyio
async def test_no_automatic_delivery_preserves_configured_success_and_payment_receipt(checkout):
    payment, buyer, owner, _ = checkout
    payment.tariff_snapshot["hasDelivery"] = False

    await payment_fulfillment.process_client_payment_fulfillment(payment.id, None)

    assert payment.fulfillment_status == "succeeded"
    assert "Переход из старого сценария" in buyer.send_message.await_args.kwargs["text"]
    assert "Автоматическая выдача не настроена для этого тарифа" in owner.send_message.await_args.args[1]

@pytest.mark.anyio
async def test_max_failed_group_does_not_claim_join_or_request_repayment(monkeypatch, checkout):
    payment, _, owner, _ = checkout
    payment.bot.platform = "max"
    payment.tariff_snapshot["deliverables"] = [{"type": "group", "chatId": "-1001"}]
    api = AsyncMock()
    monkeypatch.setattr(max_access, "max_client", AsyncMock(return_value=api))
    monkeypatch.setattr(max_access, "verify_groups", AsyncMock())
    monkeypatch.setattr(max_access, "_grant_group", AsyncMock(side_effect=ValueError("not a member")))

    await payment_fulfillment.process_client_payment_fulfillment(payment.id, None)
    await payment_fulfillment.process_client_payment_fulfillment(payment.id, None)

    assert payment.fulfillment_status == "retry"
    api.send_message.assert_awaited_once()
    assert "Оплата подтверждена" in api.send_message.await_args.args[1]
    assert "Не оплачивайте повторно" in api.send_message.await_args.args[1]
    assert "Участие" not in api.send_message.await_args.args[1]
    assert "Выдача пока не подтверждена" in owner.send_message.await_args.args[1]
