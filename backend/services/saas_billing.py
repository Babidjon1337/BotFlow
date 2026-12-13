"""YooKassa billing for BotFlow bot subscriptions (990 ₽/мес + доплаты)."""

import json
import uuid
from datetime import datetime, timezone, timedelta
from services.billing_cards import valid_email
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from config import (
    SAAS_BOT_BASE_PRICE_RUB,
    SAAS_YOOKASSA_SECRET_KEY,
    SAAS_YOOKASSA_SHOP_ID,
    SAAS_YOOKASSA_VAT_CODE,
    WEBAPP_URL,
)
from database.requests.billing_rq import (
    apply_successful_saas_payment,
    create_saas_payment,
    defer_subscription_retry,
    get_last_paid_amount,
    mark_saas_payment_failed,
    mark_saas_payment_failed_by_id,
    SaasPaymentInvariantError,
    set_saas_payment_provider_id,
)
from services.security import crypto


class BillingError(ValueError):
    pass


class BillingProviderUnavailable(RuntimeError):
    """YooKassa could not be reached for mandatory server verification."""


PRODUCTS = {
    # Единственный продукт: подписка бота. Базовая цена — 990 ₽/мес,
    # итоговая сумма может быть выше за счёт доплат за функционал (bot_pricing).
    "pro": ("pro_initial", SAAS_BOT_BASE_PRICE_RUB, "Подписка бота BotFlow"),
    # Совместимость со старыми клиентами Mini App: те же 990 ₽/мес.
    "basic": ("pro_initial", SAAS_BOT_BASE_PRICE_RUB, "Подписка бота BotFlow"),
    "subscription": ("pro_initial", SAAS_BOT_BASE_PRICE_RUB, "Подписка бота BotFlow"),
}


def _credentials() -> tuple[str, str]:
    if not SAAS_YOOKASSA_SHOP_ID or not SAAS_YOOKASSA_SECRET_KEY:
        raise BillingError("Платёжные реквизиты YooKassa для сервиса не настроены.")
    return SAAS_YOOKASSA_SHOP_ID, SAAS_YOOKASSA_SECRET_KEY


async def create_checkout(
    user_id: int,
    product_key: str,
    *,
    receipt_email: str | None = None,
    amount_rub: int | None = None,
    bot_id: int | None = None,
    offer_accepted: bool = False,
    auto_renew: bool = False,
) -> dict[str, str]:
    """Создаёт платёж подписки. amount_rub задаёт итог с доплатами за функционал.

    bot_id — per-bot модель: платёж относится к подписке конкретного бота.
    """
    try:
        product, base_amount, description = PRODUCTS[product_key]
    except KeyError as exc:
        raise BillingError("Неизвестный тариф или продукт.") from exc

    amount = int(amount_rub) if amount_rub else base_amount
    if amount < SAAS_BOT_BASE_PRICE_RUB:
        raise BillingError("Сумма подписки меньше базовой цены")

    consent_at = datetime.now(timezone.utc) if offer_accepted else None
    _credentials()
    receipt = make_receipt(receipt_email, amount, description)
    payment = await reserve(
        user_id, product, amount, expected_email=receipt_email, bot_id=bot_id,
        offer_accepted_at=consent_at,
        recurring_consent_at=consent_at if auto_renew else None,
    )
    metadata: dict[str, str] = {
        "saas_payment_id": str(payment.id),
        "user_id": str(user_id),
        "product": product,
    }
    if bot_id is not None:
        metadata["bot_id"] = str(bot_id)
    payload: dict[str, Any] = {
        "amount": {"value": f"{amount:.2f}", "currency": "RUB"},
        "capture": True,
        "confirmation": {
            "type": "redirect",
            "return_url": WEBAPP_URL or "https://t.me/",
        },
        "description": description,
        "metadata": metadata,
    }
    payload["receipt"] = receipt
    if auto_renew:
        payload["save_payment_method"] = True
    data = await submit(payment, payload)
    try:
        await set_saas_payment_provider_id(payment.id, data["id"], (data.get("confirmation") or {}).get("confirmation_url"))
        return {
            "paymentId": str(payment.id),
            "confirmationUrl": data["confirmation"]["confirmation_url"],
        }
    except (KeyError, TypeError) as exc:
        raise BillingError("YooKassa вернула некорректные данные платежа.") from exc


async def verify_billing_notification(payload: dict[str, Any]) -> tuple[bool, Any | None]:
    """Verify YooKassa state, then apply the corresponding SaaS entitlement."""
    payment_id = payload.get("object", {}).get("id")
    if not isinstance(payment_id, str) or not payment_id or not payment_id.replace("-", "").isalnum():
        raise BillingError("Отсутствует идентификатор платежа YooKassa.")
    shop_id, secret_key = _credentials()
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                f"https://api.yookassa.ru/v3/payments/{payment_id}",
                auth=(shop_id, secret_key),
            )
    except httpx.HTTPError as exc:
        raise BillingProviderUnavailable(
            "Проверка платежа в YooKassa временно недоступна."
        ) from exc
    if response.status_code >= 500:
        raise BillingProviderUnavailable("Проверка платежа в YooKassa временно недоступна.")
    if response.status_code != 200:
        raise BillingError("Платёж не найден в системе YooKassa.")

    payment = response.json()
    if payment.get("id") != payment_id:
        raise BillingError("Идентификатор платежа не совпадает.")
    metadata = payment.get("metadata") or {}
    # Card binding is confirmed by an authenticated Mini App request after the
    # YooKassa redirect. The webhook acknowledges it but never replaces a card
    # before the owner explicitly consented and the setup is re-checked.
    if metadata.get("payment_method_setup_id"):
        return False, None
    try:
        local_payment_id = uuid.UUID(str(metadata["saas_payment_id"]))
        user_id = int(metadata["user_id"])
        product = str(metadata["product"])
        amount = Decimal(str(payment["amount"]["value"]))
        currency = str(payment["amount"]["currency"])
    except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
        raise BillingError("Платёж не относится к биллингу BotFlow.") from exc

    try:
        if payment.get("status") == "canceled":
            user = await mark_saas_payment_failed(
                local_payment_id,
                provider_payment_id=str(payment_id),
                amount=amount,
                currency=currency,
                user_id=user_id,
                product=product,
            )
            return False, user
        if payment.get("status") != "succeeded" or payment.get("paid") is not True:
            raise BillingError("Платёж в YooKassa не был успешно завершён.")

        method = payment.get("payment_method") or {}
        method_id = method.get("id") if method.get("saved") else None
        method_enc = crypto.encrypt(method_id) if method_id else None
        return await apply_successful_saas_payment(
            local_payment_id,
            provider_payment_id=str(payment_id),
            amount=amount,
            currency=currency,
            user_id=user_id,
            product=product,
            payment_method_enc=method_enc,
            payment_method_title=(method.get("title") if method_enc else None),
        )
    except SaasPaymentInvariantError as exc:
        raise BillingError("Подтверждённый платёж не совпадает с заказом системы.") from exc


async def create_recurring_payment(
    user,
    amount_rub: int | None = None,
    *,
    bot_id: int | None = None,
    attempt: int | None = None,
    offer_accepted: bool = False,
    auto_renew: bool = False,
):
    """Одно серверное продление подписки; выдача остаётся webhook-driven.

    Сумма продления берётся из последнего успешного платежа пользователя,
    поэтому доплаты за функционал сохраняются при автосписании.
    bot_id — продление per-bot подписки (сумма = цена этого бота).
    """
    if not user.subscription_payment_method_enc:
        raise BillingError("Сохранённый способ оплаты не найден.")
    _credentials()
    amount = int(amount_rub) if amount_rub else await get_last_paid_amount(user.id)
    consent_at = datetime.now(timezone.utc) if offer_accepted else None
    receipt = make_receipt(user.email, amount, "Подписка бота BotFlow на 30 дней")
    payment = await reserve(
        user.id,
        "pro_renewal",
        amount,
        expected_method=user.subscription_payment_method_enc, expected_email=user.email,
        attempt=attempt if attempt is not None else user.subscription_retry_count + 1,
        bot_id=bot_id,
        offer_accepted_at=consent_at,
        recurring_consent_at=consent_at if auto_renew else None,
    )
    method_id = crypto.decrypt(user.subscription_payment_method_enc)
    metadata = {
        "saas_payment_id": str(payment.id),
        "user_id": str(user.id),
        "product": "pro_renewal",
    }
    if bot_id is not None:
        metadata["bot_id"] = str(bot_id)
    payload = {
        "amount": {"value": f"{amount:.2f}", "currency": "RUB"},
        "capture": True,
        "payment_method_id": method_id,
        "description": "Продление подписки бота BotFlow",
        "metadata": metadata,
    }
    payload["receipt"] = receipt
    data = await submit(payment, payload)
    await set_saas_payment_provider_id(payment.id, data["id"], (data.get("confirmation") or {}).get("confirmation_url"))
    if data.get("status") == "canceled":
        await verify_billing_notification({"object": {"id": data["id"]}})
        raise BillingError("Платёж за продление был отклонён банком или YooKassa.")
    if data.get("status") == "succeeded" and data.get("paid") is True:
        return await verify_billing_notification({"object": {"id": data["id"]}})
    if bot_id is None:
        await defer_subscription_retry(user.id)
    return False, None


async def create_card_binding(user_id: int) -> dict[str, str]:
    """Start YooKassa's zero-amount card verification; token is saved only after confirmation."""
    from database.models import PaymentMethodSetup, async_session
    from sqlalchemy import update

    setup_id = uuid.uuid4()
    shop_id, secret_key = _credentials()
    payload = {
        "type": "bank_card",
        "confirmation": {
            "type": "redirect",
            "return_url": WEBAPP_URL or "https://t.me/",
        },
        "metadata": {"payment_method_setup_id": str(setup_id), "user_id": str(user_id)},
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                "https://api.yookassa.ru/v3/payment_methods",
                json=payload,
                auth=(shop_id, secret_key),
                headers={"Idempotence-Key": str(setup_id)},
            )
    except httpx.HTTPError as exc:
        raise BillingError("YooKassa временно недоступна. Попробуйте позже.") from exc
    if response.status_code != 200:
        raise BillingError("Не удалось начать привязку карты. Проверьте настройки YooKassa.")
    data = response.json()
    try:
        confirmation_url = (data.get("confirmation") or {}).get("confirmation_url")
        if not confirmation_url and not (data.get("status") == "active" and data.get("saved") is True):
            raise BillingError("ЮKassa не подтвердила привязку карты.")
        provider_payment_id = str(data["id"])
    except (KeyError, TypeError) as exc:
        raise BillingError("YooKassa вернула некорректные данные.") from exc

    async with async_session() as session:
        await session.execute(update(PaymentMethodSetup).where(
            PaymentMethodSetup.user_id == user_id,
            PaymentMethodSetup.status == "pending",
        ).values(status="failed"))
        session.add(PaymentMethodSetup(
            id=setup_id,
            user_id=user_id,
            yookassa_payment_id=provider_payment_id,
            status="pending",
            consent_at=datetime.now(timezone.utc),
        ))
        await session.commit()
    return {"setupId": str(setup_id), "confirmationUrl": confirmation_url or ""}

async def reserve(*args, **kwargs):
    try:
        return await create_saas_payment(*args, **kwargs)
    except SaasPaymentInvariantError as exc:
        raise BillingError(str(exc)) from exc


def make_receipt(email, amount, description):
    if not valid_email(email):
        raise BillingError("Укажите корректный email для чеков в разделе «Подписка».")
    return {"customer": {"email": email}, "items": [{
        "description": description, "quantity": "1.00",
        "amount": {"value": f"{amount:.2f}", "currency": "RUB"},
        "vat_code": SAAS_YOOKASSA_VAT_CODE, "payment_mode": "full_payment",
        "payment_subject": "service",
    }]}


async def submit(payment, payload):
    from database.models import SaasPayment, async_session
    # Persist the exact request before sending. Never allocate a second key on timeout.
    async with async_session() as session:
        row = await session.get(SaasPayment, payment.id, with_for_update=True)
        if row.status != "pending":
            raise BillingError("Платёж уже обработан.")
        row.request_enc = crypto.encrypt(json.dumps(payload))
        row.checked_at = datetime.now(timezone.utc)
        await session.commit()
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                "https://api.yookassa.ru/v3/payments", json=payload, auth=_credentials(),
                headers={"Idempotence-Key": payment.idempotence_key},
            )
        if response.status_code in (400, 401, 403, 404, 422):
            await mark_saas_payment_failed_by_id(payment.id)
            raise BillingError("ЮKassa отклонила запрос. Проверьте настройки оплаты.")
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        if isinstance(exc, BillingError):
            raise
        raise BillingError("Уточняем статус платежа в ЮKassa. Повторно платить не нужно.") from exc


async def reconcile_orders():
    from database.models import SaasPayment, BotConfig, BotSubscription, User, async_session
    from sqlalchemy import select, or_
    from loggers import logger
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        rows = list(await session.scalars(select(SaasPayment).where(
            SaasPayment.status == "pending",
            SaasPayment.created_at < now - timedelta(seconds=30),
            or_(SaasPayment.checked_at.is_(None), SaasPayment.checked_at < now - timedelta(minutes=2)),
            or_(SaasPayment.yookassa_payment_id.is_not(None), SaasPayment.request_enc.is_not(None)),
        ).order_by(SaasPayment.checked_at.asc().nullsfirst()).limit(20).with_for_update(skip_locked=True)))
        for row in rows:
            row.checked_at = now
        await session.commit()
    for row in rows:
        try:
            pid = row.yookassa_payment_id
            if not pid:
                if not row.bot_id:
                    continue
                # Replay only an unchanged order inside the provider idempotency window.
                if now - row.created_at > timedelta(hours=23):
                    logger.error("Требуется ручная сверка платежа %s", row.id)
                    continue
                payload = json.loads(crypto.decrypt(row.request_enc))
                async with async_session() as session:
                    user = await session.get(User, row.user_id)
                    bot = await session.get(BotConfig, row.bot_id)
                    sub = await session.scalar(select(BotSubscription).where(BotSubscription.bot_id == row.bot_id))
                    if not bot or not user or user.is_disabled or bot.owner_id != user.id:
                        continue
                    if payload.get("payment_method_id") and (not user.subscription_payment_method_enc
                            or crypto.decrypt(user.subscription_payment_method_enc) != payload["payment_method_id"]):
                        continue
                    if row.attempt and (not sub or not sub.auto_renew or bot.status != "active"
                            or bot.lifecycle_status not in (None, "published") or sub.status != "active"
                            or not sub.ends_at or sub.ends_at > now):
                        continue
                result = await submit(row, payload)
                pid = result["id"]
                await set_saas_payment_provider_id(row.id, pid, (result.get("confirmation") or {}).get("confirmation_url"))
            applied, owner = await verify_billing_notification({"object": {"id": pid}})
            if applied and owner:
                from services.billing_notifications import notify_billing_user
                await notify_billing_user(owner.telegram_id, "✅ Оплата подтверждена. Доступ BotFlow обновлён.")
        except (BillingError, BillingProviderUnavailable):
            continue
        except Exception:
            logger.exception("Ошибка сверки заказа %s", row.id)
