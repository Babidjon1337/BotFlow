from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from services import max_dialog


@pytest.fixture
def max_dialog_context(monkeypatch):
    tariff_id = uuid4()
    tariff = SimpleNamespace(
        id=tariff_id, name="Абонемент", price=Decimal("125.50"), old_price=None,
        description="", deliverables=[], media_assets=[], payment_type="one_time",
        recurring_period=None, sales_mode="auto", manager_url=None, button_text=None,
        is_active=True,
    )
    bot = SimpleNamespace(
        id=2, platform="max", status="active", payment_provider="yookassa",
        payment_creds_enc=b"credentials", offer_url=None, offer_slug=None, funnel_schema={},
    )
    lead = SimpleNamespace(id=4, telegram_id=13, agreed_to_tos=True)
    api = SimpleNamespace(send_message=AsyncMock(), answer_callback=AsyncMock())
    monkeypatch.setattr(max_dialog, "max_client", AsyncMock(return_value=api))
    monkeypatch.setattr(max_dialog, "get_lead", AsyncMock(return_value=lead))
    monkeypatch.setattr(max_dialog, "list_tariffs_by_bot_id", AsyncMock(return_value=[tariff]))
    monkeypatch.setattr(max_dialog, "verify_groups", AsyncMock())
    return bot, lead, tariff, api


def _click(action, callback_id, *, chat_type="dialog", recipient_id=13):
    return {
        "update_type": "message_callback",
        "callback": {"user": {"user_id": 13}, "payload": action, "callback_id": callback_id},
        "message": {
            "recipient": {"chat_type": chat_type, "user_id": recipient_id},
            "body": {"mid": "mid.1234"},
        },
    }


@pytest.mark.anyio
async def test_max_tariff_checkout_reuses_order_key_for_same_offer(max_dialog_context, monkeypatch):
    bot, lead, tariff, api = max_dialog_context
    payment = SimpleNamespace(
        id=uuid4(), status="pending", provider="yookassa", amount=tariff.price,
        tariff_snapshot={"name": tariff.name},
    )
    create_payment = AsyncMock(return_value=payment)
    monkeypatch.setattr(max_dialog, "create_client_payment", create_payment)
    monkeypatch.setattr(max_dialog, "get_checkout_page_url", lambda _: "https://example.test/checkout")
    await max_dialog.handle_update(bot, _click(f"buy:{tariff.id}", "first"), None)
    await max_dialog.handle_update(bot, _click(f"buy:{tariff.id}", "second"), None)

    first, second = (call.kwargs for call in create_payment.await_args_list)
    assert first["idempotence_key"] == second["idempotence_key"]
    assert first["lead_id"] == lead.id
    assert first["bot_id"] == bot.id
    assert api.send_message.await_args.kwargs["buttons"][0][0]["url"] == "https://example.test/checkout"


@pytest.mark.anyio
async def test_max_ignores_group_and_forwarded_private_buttons(max_dialog_context, monkeypatch):
    bot, _, tariff, api = max_dialog_context
    create_payment = AsyncMock()
    monkeypatch.setattr(max_dialog, "create_client_payment", create_payment)
    await max_dialog.handle_update(bot, _click(f"buy:{tariff.id}", "group", chat_type="chat"), None)
    await max_dialog.handle_update(bot, _click(f"buy:{tariff.id}", "another-user", recipient_id=14), None)

    create_payment.assert_not_awaited()
    api.send_message.assert_not_awaited()


@pytest.mark.anyio
async def test_max_manual_invoice_is_bound_to_the_recipient(max_dialog_context, monkeypatch):
    bot, lead, _, api = max_dialog_context
    payment_id = uuid4()
    monkeypatch.setattr(
        max_dialog, "get_client_payment", AsyncMock(
            return_value=SimpleNamespace(bot_id=bot.id, lead_id=lead.id + 1)
        )
    )
    send_payment = AsyncMock()
    monkeypatch.setattr(max_dialog, "_send_payment", send_payment)
    await max_dialog.handle_update(bot, _click(f"manual_invoice:{payment_id}", "foreign"), None)

    send_payment.assert_not_awaited()
    assert "недоступен" in api.send_message.await_args.args[1]
