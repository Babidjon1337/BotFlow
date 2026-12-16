"""Core execution service for automated and manual recurring subscription charges."""

from datetime import datetime, timezone
from html import escape
import logging
from typing import Optional, Union
import uuid

from database.models import Subscription
from database.requests.bot_rq import get_bot_by_id
from database.requests.subscription_rq import (
    create_payment_attempt,
    get_subscription_by_id,
    mark_payment_attempt_failed,
    mark_payment_attempt_success,
    record_pending_attempt,
)
from services.payment_providers import get_payment_provider
from services.security import crypto

logger = logging.getLogger(__name__)


async def execute_recurring_charge(
    subscription_or_id: Union[Subscription, uuid.UUID, str],
    manual: bool = False,
) -> tuple[bool, str]:
    """Execute a single recurring charge attempt for a subscription with strict idempotency."""
    if isinstance(subscription_or_id, (uuid.UUID, str)):
        subscription = await get_subscription_by_id(subscription_or_id)
    else:
        subscription = subscription_or_id

    if not subscription:
        return False, "Подписка не найдена"

    if subscription.status == "terminated":
        return False, "Подписка прекращена."

    allowed_statuses = {"active", "past_due", "failed"} if manual else {"active", "past_due"}
    if subscription.status not in allowed_statuses:
        return False, "Подписка не допускает повторного списания."

    # Check auto_renew setting
    snapshot = subscription.tariff_snapshot or {}
    if snapshot.get("auto_renew", True) is not True:
        return False, "Автопродление отключено пользователем."

    bot_config = subscription.bot
    if not bot_config:
        bot_config = await get_bot_by_id(subscription.bot_id)
    if not bot_config:
        return False, f"Бот {subscription.bot_id} не найден."

    # Generate deterministic idempotency key for this charge cycle
    now = datetime.now(timezone.utc)
    cycle_date = (subscription.next_charge_at or now).strftime("%Y%m%d")
    idempotency_key = f"rec_{subscription.id}_{cycle_date}_{subscription.retry_count}"
    if manual:
        idempotency_key = f"rec_man_{subscription.id}_{now.strftime('%Y%m%d%H%M%S')}"

    # Lock / Create attempt
    try:
        attempt = await create_payment_attempt(
            subscription_id=subscription.id,
            provider=subscription.provider,
            amount=subscription.amount,
            currency=subscription.currency,
            idempotency_key=idempotency_key,
            manual=manual,
            expected_next_charge_at=subscription.next_charge_at,
            expected_retry_count=subscription.retry_count,
        )
    except ValueError as exc:
        return False, str(exc)
    except Exception as exc:
        # Idempotency collision means attempt already exists
        logger.warning(
            "Попытка списания с ключом %s уже существует: %s",
            idempotency_key, exc
        )
        return False, "Списание для этого периода уже находится в обработке."

    # Execute charge via provider abstraction
    tariff_title = escape(str(snapshot.get("name") or snapshot.get("title") or "Тариф"))

    try:
        provider = get_payment_provider(subscription.provider)
        charge_result = await provider.charge_recurring(
            bot_config=bot_config,
            subscription=subscription,
            attempt=attempt,
        )
    except Exception as exc:
        logger.exception("Ошибка при вызове провайдера %s: %s", subscription.provider, exc)
        # No retry when the provider could already have accepted the request.
        await record_pending_attempt(attempt.id, None)
        return False, "Неизвестный результат списания, требуется подтверждение."

    if (charge_result.status == "pending" or charge_result.error_code == "network_error"
            or (charge_result.error_code or "").startswith("http_5")):
        await record_pending_attempt(attempt.id, charge_result.provider_payment_id)
        return False, "Списание ожидает подтверждения платёжной системы."

    if charge_result.success and charge_result.status == "succeeded":
        _, updated_sub, renewal_payment = await mark_payment_attempt_success(
            attempt.id,
            provider_payment_id=charge_result.provider_payment_id,
        )

        # Notify user in client bot
        if updated_sub.status != "terminated" and subscription.user_id and bot_config.bot_token_enc:
            try:
                from aiogram import Bot
                from aiogram.client.default import DefaultBotProperties
                token = crypto.decrypt(bot_config.bot_token_enc)
                bot = Bot(token=token, default=DefaultBotProperties(parse_mode="HTML"))
                await bot.send_message(
                    chat_id=subscription.user_id,
                    text=(
                        f"<b>Подписка продлена</b>\n"
                        f"Тариф: {tariff_title}\n"
                        f"Сумма: {subscription.amount:.2f} {escape(subscription.currency)}\n"
                        "Посмотреть подписку и настроить автосписание: /sub."
                    ),
                )
                await bot.session.close()
            except Exception as e:
                logger.warning("Не удалось отправить сообщение клиенту о продлении: %s", e)

        # Renewal payments are written to the same payment ledger as first
        # purchases. This makes them visible in the owner's audience and sales
        # history, while the outbox retries owner notifications safely.
        try:
            from services.payment_fulfillment import process_client_payment_fulfillment

            await process_client_payment_fulfillment(renewal_payment.id, None)
        except Exception as e:
            logger.warning("Не удалось обработать запись продления %s: %s", renewal_payment.id, e)

        logger.info("Успешное списание по подписке %s: %s %s", subscription.id, subscription.amount, subscription.currency)
        return True, "Платёж успешно выполнен"

    else:
        # Failure handling
        attempt, updated_sub = await mark_payment_attempt_failed(
            attempt.id,
            error_code=charge_result.error_code,
            error_message=charge_result.error_message,
        )

        # Only the expiry worker can confirm removal from a chat.
        # A concurrent cancellation also prevents promising another attempt.
        if updated_sub.status in {"failed", "past_due"} and subscription.user_id and bot_config.bot_token_enc:
            if updated_sub.status == "failed":
                message = (
                    f"<b>Не удалось продлить подписку</b>\n"
                    f"Автосписание за «{tariff_title}» не прошло после нескольких попыток. "
                    "Проверьте подписку в /sub."
                )
            else:
                message = f"<b>Автосписание не прошло</b>\nТариф: {tariff_title}. "
                next_charge = updated_sub.next_charge_at
                if next_charge:
                    if next_charge.tzinfo is None:
                        next_charge = next_charge.replace(tzinfo=timezone.utc)
                    date = next_charge.astimezone(timezone.utc).strftime("%d.%m.%Y %H:%M UTC")
                    message += f"Следующая попытка запланирована на {date}. "
                message += "Проверьте подписку в /sub."
            try:
                from aiogram import Bot
                from aiogram.client.default import DefaultBotProperties

                token = crypto.decrypt(bot_config.bot_token_enc)
                bot = Bot(token=token, default=DefaultBotProperties(parse_mode="HTML"))
                try:
                    await bot.send_message(chat_id=subscription.user_id, text=message)
                finally:
                    await bot.session.close()
            except Exception:
                logger.warning("Не удалось отправить уведомление о неуспешном продлении: %s", subscription.id)

        logger.warning(
            "Не удалось списать оплату по подписке %s: %s (статус: %s)",
            subscription.id, charge_result.error_message, updated_sub.status
        )
        return False, charge_result.error_message or "Списание отклонено"
