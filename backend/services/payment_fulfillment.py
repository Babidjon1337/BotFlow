"""Durable, retryable delivery for verified client-bot payments."""

from html import escape
import uuid

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties

from config import MAIN_BOT_TOKEN
from database.requests.bot_rq import get_bot_by_id
from database.requests.chat_access_rq import get_chat_access_grants_for_payment
from database.requests.client_payment_rq import (
    claim_client_payment_fulfillment,
    claim_owner_payment_notification,
    get_client_payment,
    mark_client_payment_fulfilled,
    mark_client_payment_fulfillment_failed,
    mark_owner_payment_notification_failed,
    mark_owner_payment_notification_sent,
)
from loggers import logger
from services.payment_link import send_success_message
from services.security import crypto


def _money(amount, currency: str) -> str:
    precision = ",.0f" if amount == amount.to_integral_value() else ",.2f"
    symbol = "₽" if currency.upper() == "RUB" else escape(currency)
    return f"{format(amount, precision).replace(',', ' ').replace('.', ',')} {symbol}"


def _chat_targets(snapshot) -> set[str]:
    items = snapshot.get("deliverables") or []
    if items:
        return {
            str(item.get("chatId") or item.get("chat_id") or "").strip()
            for item in items if isinstance(item, dict) and item.get("type") in ("group", "channel")
        }
    legacy_kind = snapshot.get("action_type") or snapshot.get("actionType")
    data = snapshot.get("action_data") or snapshot.get("actionData")
    if legacy_kind == "group" and data:
        from services.chat_access import _parse_chat_ids

        return set(_parse_chat_ids(str(data)))
    return set()


async def _owner_delivery_line(payment, platform: str, *, is_renewal: bool) -> str:
    snapshot = payment.tariff_snapshot or {}
    targets = _chat_targets(snapshot)
    next_step = (
        "Проверьте права бота в закрытом чате и настройки выдачи."
        if targets else "Проверьте настройки выдачи в BotFlow."
    )
    pending = f"Выдача пока не подтверждена. {next_step}"
    if not snapshot.get("has_delivery", snapshot.get("hasDelivery", True)):
        return "Автоматическая выдача не настроена для этого тарифа."
    if is_renewal and platform != "max":
        # Telegram renewal extends a paid period but not necessarily membership.
        return "Статус подписки можно посмотреть в «Аудитории»."
    if payment.fulfillment_status != "succeeded":
        return pending
    if not targets:
        return "Сообщение покупателю отправлено."
    grants = await get_chat_access_grants_for_payment(payment.id)
    if platform == "max":
        active = {str(grant.chat_id) for grant in grants if grant.status == "active"}
        if not targets.issubset(active):
            return pending
        group = "группе" if len(targets) == 1 else "группах"
        return f"MAX подтвердил участие в {group}."
    invited = {str(grant.chat_id) for grant in grants if grant.status in ("issued", "active")}
    if not targets.issubset(invited):
        return pending
    # A Telegram invite/request is not proof of membership; don't conflate the two.
    invite = "Приглашение отправлено." if len(targets) == 1 else "Приглашения отправлены."
    waiting = {str(grant.chat_id) for grant in grants if grant.status == "issued"}
    if targets & waiting:
        return f"{invite} Вступление ещё не подтверждено."
    return invite


async def _notify_owner(payment, http_session) -> None:
    bot_config = await get_bot_by_id(payment.bot_id)
    if not bot_config:
        raise RuntimeError("Bot configuration is unavailable")
    if not MAIN_BOT_TOKEN:
        raise RuntimeError("MAIN_BOT_TOKEN is not configured")

    snapshot = payment.tariff_snapshot or {}
    is_renewal = snapshot.get("is_recurring_renewal") is True
    is_free = payment.provider == "free"
    heading = "Запрос на бесплатный доступ" if is_free else (
        f"Оплата за продление · {_money(payment.amount, payment.currency)}" if is_renewal else
        f"Заказ оплачен · {_money(payment.amount, payment.currency)}"
    )
    name = str(payment.lead.first_name or "").strip()
    username = str(payment.lead.username or "").strip().lstrip("@")
    if username:
        label = f"{name} (@{username})" if name and name.casefold() != username.casefold() else f"@{username}"
    else:
        label = name or f"ID {payment.lead.telegram_id}"
    tariff = str(snapshot.get("name") or snapshot.get("title") or "Тариф")
    platform = "MAX" if bot_config.platform == "max" else "Telegram"
    delivery_line = await _owner_delivery_line(payment, bot_config.platform, is_renewal=is_renewal)

    # Operational sales notifications always use the main BotFlow bot, even for MAX sales.
    bot = Bot(
        token=MAIN_BOT_TOKEN,
        session=http_session,
        default=DefaultBotProperties(parse_mode="HTML"),
    )
    try:
        await bot.send_message(
            bot_config.owner.telegram_id,
            f"<b>{heading}</b>\n"
            f"{escape(str(bot_config.display_name))} · {platform}\n"
            f"Тариф: {escape(tariff)}\n"
            f"Покупатель: {escape(label)}\n\n"
            f"{delivery_line}",
        )
    finally:
        if http_session is None:
            await bot.session.close()


async def _notify_buyer_delivery_pending(payment, http_session) -> None:
    if payment.provider == "free":
        text = "Бесплатный тариф оформлен, но выдача пока не подтверждена."
    else:
        text = "Оплата подтверждена. Выдача пока не завершилась. Не оплачивайте повторно."
    text += " Если доступ не появится, обратитесь к владельцу бота."
    if payment.bot.platform == "max":
        from services.max_access import max_client

        api = await max_client(payment.bot_id)
        await api.send_message(payment.lead.telegram_id, text)
        return
    # The pending notice is best-effort and only attempted for the first claim.
    from aiogram import Bot as ClientBot

    bot = ClientBot(token=crypto.decrypt(payment.bot.bot_token_enc), session=http_session)
    try:
        await bot.send_message(chat_id=payment.lead.telegram_id, text=text)
    finally:
        if http_session is None:
            await bot.session.close()


async def process_client_payment_fulfillment(
    payment_id: uuid.UUID, http_session
) -> dict[str, bool]:
    """Attempt buyer delivery and owner notification as independent outbox jobs."""
    result = {"access_delivered": False, "owner_notified": False}

    claimed = await claim_client_payment_fulfillment(payment_id)
    if claimed:
        payment = await get_client_payment(payment_id)
        try:
            if not payment:
                raise RuntimeError("Client payment disappeared during fulfillment")
            if getattr(payment.bot, "platform", None) == "max":
                from services.max_access import deliver_max_payment
                await deliver_max_payment(payment)
            else:
                await send_success_message(
                    tg_bot_id=payment.bot.tg_bot_id,
                    telegram_id=payment.lead.telegram_id,
                    http_session=http_session,
                    tariff_snapshot=payment.tariff_snapshot,
                    client_payment=payment,
                )
        except Exception as exc:
            await mark_client_payment_fulfillment_failed(payment_id, str(exc))
            logger.exception("Не удалось выдать оплаченное содержимое %s", payment_id)
            if payment is not None and claimed.fulfillment_attempts == 1:
                try:
                    await _notify_buyer_delivery_pending(payment, http_session)
                except Exception:
                    logger.warning("Не удалось отправить уведомление об ожидающей выдаче %s", payment_id)
        else:
            await mark_client_payment_fulfilled(payment_id)
            result["access_delivered"] = True

    owner_claim = await claim_owner_payment_notification(payment_id)
    if owner_claim:
        payment = await get_client_payment(payment_id)
        try:
            if not payment:
                raise RuntimeError("Client payment disappeared before owner notification")
            await _notify_owner(payment, http_session)
        except Exception as exc:
            await mark_owner_payment_notification_failed(payment_id, str(exc))
            logger.exception("Не удалось уведомить владельца об оплате %s", payment_id)
        else:
            await mark_owner_payment_notification_sent(payment_id)
            result["owner_notified"] = True

    return result
