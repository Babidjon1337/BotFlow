"""Recover successful YooKassa payments when a webhook was missed."""

import uuid

from database.requests.client_payment_rq import (
    get_client_payment,
    mark_client_payment_succeeded,
)
from database.requests.subscription_rq import create_subscription_from_payment
from database.requests.user_rq import update_lead_email
from services.payment_fulfillment import process_client_payment_fulfillment
from services.payment_webhook import (
    PaymentProviderUnavailable,
    PaymentWebhookError,
    extend_subscription_access,
    verify_payment_notification,
)


async def reconcile_yookassa_client_payment(
    payment_id: uuid.UUID | str,
    http_session=None,
) -> bool:
    """Verify provider state and complete the same durable flow as a webhook."""
    payment = await get_client_payment(payment_id)
    if (
        not payment
        or payment.provider != "yookassa"
        or not payment.provider_payment_id
        or not payment.bot
        or payment.status not in {"pending", "succeeded"}
    ):
        return False

    notification = {
        "event": "payment.succeeded",
        "object": {"id": payment.provider_payment_id},
    }
    try:
        verified = await verify_payment_notification(
            "yookassa", payment.bot, notification, {}
        )
    except PaymentWebhookError:
        # A non-successful provider state is expected during checkout polling.
        return False
    except PaymentProviderUnavailable:
        return False

    if (
        verified.provider != payment.provider
        or verified.client_payment_id != payment.id
        or verified.payment_id != payment.provider_payment_id
        or verified.amount != payment.amount
        or verified.currency != payment.currency
    ):
        return False

    newly_paid = False
    if payment.status != "succeeded":
        payment, newly_paid = await mark_client_payment_succeeded(
            payment_id=payment.id,
            bot_id=payment.bot_id,
            provider=verified.provider,
            provider_payment_id=verified.payment_id,
            amount=verified.amount,
            currency=verified.currency,
            telegram_id=verified.telegram_id,
        )

    if verified.customer_email and payment.lead_id:
        await update_lead_email(payment.lead_id, verified.customer_email)

    await process_client_payment_fulfillment(payment.id, http_session)

    snapshot = payment.tariff_snapshot if isinstance(payment.tariff_snapshot, dict) else {}
    if snapshot.get("payment_type") == "recurring" or snapshot.get("paymentType") == "recurring":
        if newly_paid and getattr(payment.bot, "platform", None) != "max":
            await extend_subscription_access(payment.id)
        await create_subscription_from_payment(
            payment=payment,
            binding_id=(
                verified.payment_method_id if verified.payment_method_saved else None
            ),
            subscription_id=None,
        )

    return True
