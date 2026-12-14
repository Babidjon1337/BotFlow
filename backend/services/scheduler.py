from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.events import EVENT_JOB_EXECUTED, EVENT_JOB_ERROR
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram import Bot
from aiogram.exceptions import (
    TelegramUnauthorizedError,
    TelegramForbiddenError,
    TelegramBadRequest,
    TelegramRetryAfter,
    TelegramAPIError,
)
import asyncio
from datetime import datetime, timezone, timedelta
from html import escape

from schemas.funnel import FunnelSchemaV2, FunnelSchemaOld
from database.requests import *
from services.security import crypto
from loggers import logger
from keyboard.user_kb import *
from services.funnel_message import send_funnel_node_message
from services.manager_link import build_manager_deep_link
from database.requests.billing_rq import (
    get_last_paid_amount,
    get_users_due_for_subscription_renewal,
)
from services.billing_notifications import notify_billing_user
from services.saas_billing import BillingError, create_recurring_payment
from database.requests.bot_rq import (
    enforce_non_pro_bot_limits,
    claim_expired_bot_subscription,
    finalize_bot_subscription_expiry,
    get_published_bots_for_webhook_check,
    get_bot_subscriptions_due_for_renewal,
    get_expired_published_bots,
    get_expired_account_subscription_bots,
    get_subscription_paused_bots_to_resume,
    release_bot_subscription_expiry_claim,
    set_bot_lifecycle_state,
)
from services.bot_lifecycle import BotLifecycleService
from database.models import Lead, ClientPayment
from config import BILLING_ENABLED, PROXY_URL, SAAS_BOT_BASE_PRICE_RUB, SECRET_KEY, TG_WEBHOOK_URL
from database.requests.client_payment_rq import (
    get_due_client_payment_delivery_ids,
    get_due_yookassa_payment_reconciliation_ids,
)
from services.payment_fulfillment import process_client_payment_fulfillment
from services.payment_reconciliation import reconcile_yookassa_client_payment
from services.broadcast import run_broadcast_sending
from database.requests.broadcast_rq import (
    claim_queued_broadcast,
    prune_broadcast_history,
    requeue_stale_sending_broadcasts,
)

scheduler = AsyncIOScheduler()
shared_scheduler_session = AiohttpSession(proxy=PROXY_URL) if PROXY_URL else AiohttpSession()
scheduler_runtime: dict[str, dict[str, str | None]] = {}


async def _connected_chats(bot):
    from database.requests.connected_chat_rq import list_connected_chats
    return {item.chat_id for item in await list_connected_chats(bot.id)}


async def _published_tariffs(bot):
    from database.requests.tariff_rq import list_tariffs_by_bot_id
    return await list_tariffs_by_bot_id(bot.id)


bot_lifecycle_service = BotLifecycleService(
    connected_chat_ids_for=_connected_chats, tariffs_for=_published_tariffs,
)


async def check_reminders_job():
    tasks = await get_reminder_tasks(limit=100)
    if not tasks:
        return

    tasks_by_bot = {}
    for task in tasks:
        if task.bot_id not in tasks_by_bot:
            tasks_by_bot[task.bot_id] = []
        tasks_by_bot[task.bot_id].append(task)

    # Bounded concurrency: max 5 bots sending concurrently to prevent CPU/network spikes
    semaphore = asyncio.Semaphore(5)

    async def _send_with_limit(bot_id: int, bot_tasks: list):
        async with semaphore:
            return await send_bot_reminders(bot_id, bot_tasks)

    coroutines = [
        _send_with_limit(bot_id, bot_tasks)
        for bot_id, bot_tasks in tasks_by_bot.items()
    ]
    grouped_results = await asyncio.gather(*coroutines)

    task_ids_to_delete = []
    task_ids_to_postpone = []
    for bot_results in grouped_results:
        for result_dict in bot_results:
            for task_id, status in result_dict.items():
                if status != "keep_for_retry":
                    task_ids_to_delete.append(task_id)
                else:
                    task_ids_to_postpone.append(task_id)

    if task_ids_to_delete:
        await delete_list_tasks(task_ids_to_delete)
    if task_ids_to_postpone:
        await postpone_tasks(task_ids_to_postpone, delay_seconds=180)


async def renew_pro_subscriptions_job():
    """Автопродление подписок; каждая попытка идемпотентна в YooKassa."""
    if not BILLING_ENABLED:
        return
    users = await get_users_due_for_subscription_renewal()
    for user in users:
        try:
            amount = await get_last_paid_amount(user.id)
            was_applied, renewed_user = await create_recurring_payment(user, amount)
            if was_applied and renewed_user:
                await notify_billing_user(
                    renewed_user.telegram_id,
                    f"✅ С карты списано <b>{amount:,} ₽</b>".replace(",", " ")
                    + ". Подписка продлена на 30 дней.",
                )
        except BillingError as exc:
            logger.warning("Не удалось запустить продление подписки для %s: %s", user.id, exc)
            if user.subscription_retry_count >= 2:
                await enforce_non_pro_bot_limits(user.id)
                await notify_billing_user(
                    user.telegram_id,
                    "❌ Не удалось продлить подписку после трёх попыток. Боты остановлены; настройки и клиенты сохранены — оплатите, и публикация вернётся.",
                )
            else:
                await notify_billing_user(
                    user.telegram_id,
                    "⚠️ Не удалось автоматически продлить <b>подписку</b>. Мы повторим попытку завтра.",
                )


async def renew_bot_subscriptions_job():
    """Автопродление per-bot подписок: каждый бот списывается по своей цене."""
    from services.billing_cards import valid_email
    if not BILLING_ENABLED:
        return
    for subscription, bot_config, user in await get_bot_subscriptions_due_for_renewal():
        if not valid_email(user.email):
            from database.requests.bot_rq import set_bot_subscription_auto_renew
            await set_bot_subscription_auto_renew(bot_config.id, False)
            await notify_billing_user(user.telegram_id, "Не хватает email для чека. Автопродление отключено. Укажите почту и оплатите бота в разделе «Подписка».", manage=True)
            continue
        amount = subscription.amount_rub or SAAS_BOT_BASE_PRICE_RUB
        try:
            # A revoked Telegram token must not trigger a new paid period.
            try:
                if getattr(bot_config, "platform", None) == "max":
                    from services.max_access import max_client
                    client_bot = await max_client(bot_config.id)
                else:
                    client_bot = Bot(token=crypto.decrypt(bot_config.bot_token_enc), session=shared_scheduler_session)
                await client_bot.get_me()
            except TelegramUnauthorizedError:
                await set_bot_lifecycle_state(bot_config.id, "paused", "integration")
                await notify_billing_user(user.telegram_id, "Telegram отклонил токен бота. Обновите токен перед запуском. Продление приостановлено.")
                continue
            except Exception:
                logger.warning("Не удалось проверить Telegram перед продлением бота %s", bot_config.id)
                continue
            was_applied, _ = await create_recurring_payment(
                user,
                amount,
                bot_id=bot_config.id,
                attempt=subscription.retry_count + 1,
            )
            if was_applied:
                await notify_billing_user(
                    user.telegram_id,
                    f"✅ С карты списано <b>{amount:,} ₽</b>".replace(",", " ")
                    + f" — подписка бота <b>{escape(bot_config.display_name)}</b> продлена на 30 дней.",
                )
        except BillingError as exc:
            logger.warning(
                "Не удалось продлить подписку бота %s: %s", bot_config.id, exc
            )
            from database.requests.bot_rq import get_bot_subscription
            latest = await get_bot_subscription(bot_config.id)
            if latest and latest.retry_count > subscription.retry_count:
                suffix = ("Попытки исчерпаны. Оплатите вручную." if latest.retry_count >= 3
                          else "Повторим через день." if latest.retry_count == 1 else "Повторим через два дня.")
                await notify_billing_user(user.telegram_id,
                    f"Не удалось продлить «{escape(bot_config.display_name)}». {suffix} В разделе «Подписка» можно оплатить или сменить карту.", manage=True)
        except Exception:
            logger.exception("Ошибка продления бота %s", bot_config.id)


async def billing_maintenance_job():
    from database.models import BotConfig, BotSubscription as Sub, User, async_session
    from services.saas_billing import reconcile_orders
    from services.billing_cards import valid_email
    from sqlalchemy import select, or_
    if not BILLING_ENABLED:
        return
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        rows = (await session.execute(select(Sub, BotConfig, User)
            .join(BotConfig, BotConfig.id == Sub.bot_id).join(User, User.id == BotConfig.owner_id)
            .where(Sub.status == "active", Sub.auto_renew.is_(True),
                   Sub.ends_at > now, Sub.ends_at <= now + timedelta(days=3),
                   Sub.reminded_until.is_distinct_from(Sub.ends_at),
                   BotConfig.status == "active", BotConfig.has_lifetime_license.is_(False),
                   User.is_vip_permanent.is_(False), User.is_disabled.is_(False),
                   or_(User.subscription_ends_at.is_(None), User.subscription_ends_at <= now))
            .limit(50).with_for_update(of=Sub, skip_locked=True))).all()
        for sub, bot, user in rows:
            sub.reminded_until = sub.ends_at
        await session.commit()
    for sub, bot, user in rows:
        date = (sub.ends_at + timedelta(hours=3)).strftime("%d.%m в %H:%M МСК")
        note = "" if valid_email(user.email) else " Укажите email для чека, иначе продление не пройдёт."
        await notify_billing_user(user.telegram_id,
            f"«{escape(bot.display_name)}» · {date} планируется списание {sub.amount_rub or SAAS_BOT_BASE_PRICE_RUB} ₽ за 30 дней. Управление в разделе «Подписка».{note}", manage=True)
    await reconcile_orders()


async def expire_bot_subscriptions_job():
    """Pause only the published bot whose dedicated subscription has ended."""
    bots = await get_expired_published_bots(limit=50)
    if not bots:
        return
    semaphore = asyncio.Semaphore(5)

    async def _process_expire_bot(bot_config):
        async with semaphore:
            if not await claim_expired_bot_subscription(bot_config.id):
                return
            try:
                if getattr(bot_config, "platform", None) != "max":
                    token = crypto.decrypt(bot_config.bot_token_enc)
                    bot = Bot(token=token, session=shared_scheduler_session)
                    await bot.delete_webhook()
                await bot_lifecycle_service.transition(
                    bot_config, "paused", reason="subscription"
                )
                await set_bot_lifecycle_state(
                    bot_config.id,
                    bot_config.lifecycle_status,
                    bot_config.pause_reason,
                )
                await finalize_bot_subscription_expiry(bot_config.id)
            except Exception as exc:
                await release_bot_subscription_expiry_claim(bot_config.id)
                logger.warning(
                    "Не удалось остановить бота %s после окончания подписки: %s",
                    bot_config.id,
                    exc,
                )

    await asyncio.gather(*[_process_expire_bot(b) for b in bots])


async def expire_account_subscription_bots_job():
    """Останавливает платных ботов владельцев, чья подписка аккаунта закончилась.

    Бесплатные (lifetime) боты и админы продолжают работать. Настройки и клиенты
    сохраняются — после оплаты публикация вернётся автоматически.
    """
    bots = await get_expired_account_subscription_bots(limit=50)
    if not bots:
        return
    semaphore = asyncio.Semaphore(5)

    async def _process_expire_account_bot(bot_config):
        async with semaphore:
            try:
                if getattr(bot_config, "platform", None) != "max":
                    token = crypto.decrypt(bot_config.bot_token_enc)
                    bot = Bot(token=token, session=shared_scheduler_session)
                    await bot.delete_webhook()
                await bot_lifecycle_service.transition(
                    bot_config, "paused", reason="subscription"
                )
                await set_bot_lifecycle_state(
                    bot_config.id,
                    bot_config.lifecycle_status,
                    bot_config.pause_reason,
                )
                logger.info("Бот %s остановлен: подписка владельца истекла", bot_config.id)
            except Exception as exc:
                logger.warning(
                    "Не удалось остановить бота %s после истечения подписки: %s",
                    bot_config.id,
                    exc,
                )

    await asyncio.gather(*[_process_expire_account_bot(b) for b in bots])


async def resume_subscription_bots_job():
    """Возвращает публикацию ботам, остановленным из-за подписки, после оплаты."""
    bots = await get_subscription_paused_bots_to_resume(limit=50)
    if not bots:
        return
    semaphore = asyncio.Semaphore(5)

    async def _process_resume_bot(bot_config):
        async with semaphore:
            try:
                await bot_lifecycle_service.transition(bot_config, "published")
                if getattr(bot_config, "platform", None) != "max":
                    token = crypto.decrypt(bot_config.bot_token_enc)
                    bot = Bot(token=token, session=shared_scheduler_session)
                    from api_router import CLIENT_BOT_ALLOWED_UPDATES
                    await bot.set_webhook(url=f"{TG_WEBHOOK_URL.rstrip('/')}/webhook/bots/{bot_config.id}",
                                          secret_token=SECRET_KEY, allowed_updates=CLIENT_BOT_ALLOWED_UPDATES,
                                          drop_pending_updates=False)
                await set_bot_lifecycle_state(
                    bot_config.id,
                    bot_config.lifecycle_status,
                    bot_config.pause_reason,
                )
                display_title = getattr(bot_config, "name", None) or getattr(bot_config, "display_name", None) or getattr(bot_config, "username", None) or "Мой бот"
                await notify_billing_user(
                    bot_config.owner.telegram_id,
                    f"✅ Оплата получена — бот «{escape(display_title)}» снова работает.",
                )
            except Exception as exc:
                logger.warning(
                    "Не удалось вернуть бота %s после оплаты подписки: %s",
                    bot_config.id,
                    exc,
                )

    await asyncio.gather(*[_process_resume_bot(b) for b in bots])


async def reconcile_published_bot_webhooks_job():
    """Repair missing or changed webhooks for bots that are still published."""
    bots = await get_published_bots_for_webhook_check()
    if not bots:
        return

    from api_router import CLIENT_BOT_ALLOWED_UPDATES

    semaphore = asyncio.Semaphore(5)

    async def _check_and_repair(bot_config):
        async with semaphore:
            try:
                token = crypto.decrypt(bot_config.bot_token_enc)
                bot = Bot(token=token, session=shared_scheduler_session)
                expected_url = (
                    f"{TG_WEBHOOK_URL.rstrip('/')}/webhook/bots/{bot_config.id}"
                )
                info = await bot.get_webhook_info()
                if info.url == expected_url:
                    return

                from urllib.parse import urlsplit

                actual_path = urlsplit(info.url).path if info.url else None
                logger.warning(
                    "Webhook отсутствует или изменён у опубликованного бота %s "
                    "(actual_path=%s, pending=%s); восстанавливаю",
                    bot_config.id,
                    actual_path,
                    info.pending_update_count,
                )
                await bot.set_webhook(
                    url=expected_url,
                    secret_token=SECRET_KEY,
                    allowed_updates=CLIENT_BOT_ALLOWED_UPDATES,
                    drop_pending_updates=False,
                )
                verified = await bot.get_webhook_info()
                if verified.url == expected_url:
                    logger.info(
                        "Webhook автоматически восстановлен для бота %s",
                        bot_config.id,
                    )
                else:
                    logger.error(
                        "Telegram не подтвердил восстановление webhook для бота %s",
                        bot_config.id,
                    )
            except Exception as exc:
                # Do not include the exception text: transport errors can contain
                # the Telegram API URL, which embeds the bot token.
                logger.error(
                    "Проверка webhook бота %s не удалась (%s)",
                    bot_config.id,
                    type(exc).__name__,
                )

    await asyncio.gather(*[_check_and_repair(bot) for bot in bots])


async def retry_client_payment_fulfillments_job():
    """Retry paid access and owner notifications from durable payment state."""
    payment_ids = await get_due_client_payment_delivery_ids(limit=50)
    if not payment_ids:
        return
    semaphore = asyncio.Semaphore(5)

    async def _process_one(payment_id):
        async with semaphore:
            await process_client_payment_fulfillment(
                payment_id, shared_scheduler_session
            )

    await asyncio.gather(*[_process_one(pid) for pid in payment_ids])


async def reconcile_pending_yookassa_payments_job():
    """Recover succeeded YooKassa payments whose webhook did not reach us."""
    payment_ids = await get_due_yookassa_payment_reconciliation_ids(limit=50)
    if not payment_ids:
        return
    semaphore = asyncio.Semaphore(5)

    async def _reconcile_one(payment_id):
        async with semaphore:
            try:
                if await reconcile_yookassa_client_payment(
                    payment_id, shared_scheduler_session
                ):
                    logger.info(
                        "Платёж ЮKassa восстановлен по API: payment_id=%s",
                        payment_id,
                    )
            except Exception as exc:
                logger.warning(
                    "Не удалось сверить платёж ЮKassa %s (%s)",
                    payment_id,
                    type(exc).__name__,
                )

    await asyncio.gather(*[_reconcile_one(pid) for pid in payment_ids])


MAX_BROADCASTS_PER_TICK = 20


async def prune_broadcast_history_job():
    """Оставляем по 15 последних отправленных рассылок на бота, старьё удаляем."""
    deleted = await prune_broadcast_history(keep_sent=15, stale_days=14)
    if deleted:
        logger.info("История рассылок почищена: удалено %s записей", deleted)


async def process_broadcasts_job():
    """Дозирует очередь рассылок: одна заявка за раз, чтобы не душить Telegram."""
    try:
        await requeue_stale_sending_broadcasts()
        for _ in range(MAX_BROADCASTS_PER_TICK):
            broadcast = await claim_queued_broadcast()
            if broadcast is None:
                return
            try:
                from services.event_bus import event_bus
                await event_bus.publish_bot(
                    broadcast.bot_id,
                    "broadcast:status_changed",
                    {"botId": broadcast.bot_id, "broadcastId": str(broadcast.id), "status": "sending"},
                )
            except Exception as exc:
                logger.warning("SSE: ошибка отправки статуса начала рассылки: %s", exc)
            await run_broadcast_sending(
                broadcast.id, bot_session=shared_scheduler_session
            )
    except Exception as exc:
        logger.error("❌ Ошибка обработки очереди рассылок: %s", exc)


async def send_bot_reminders(bot_id: int, tasks: list[ScheduledTask]) -> list[dict]:
    results = []
    bot_config = tasks[0].lead.bot

    is_max = getattr(bot_config, "platform", None) == "max"
    if is_max:
        from services.max_access import max_client
        from services.max_dialog import _plain_text, _callback, _link
        bot = await max_client(bot_id)
    else:
        token = crypto.decrypt(bot_config.bot_token_enc)
        bot = Bot(
            token=token,
            session=shared_scheduler_session,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )

    for task in tasks:
        step_id = task.step_to_send

        try:
            node = None
            if task.raw_node_json:
                node = task.raw_node_json
            else:
                funnel_schema = bot_config.funnel_schema
                if isinstance(funnel_schema, dict):
                    nodes = funnel_schema.get("nodes")
                    if isinstance(nodes, list):
                        node = next((n for n in nodes if n.get("id") == step_id), None)
                    elif isinstance(nodes, dict):
                        node = nodes.get(step_id)

            if node:
                funnel_schema = bot_config.funnel_schema if isinstance(bot_config.funnel_schema, dict) else {}
                nodes_value = funnel_schema.get("nodes") or []
                payment_node = next(
                    (item for item in nodes_value if isinstance(item, dict) and item.get("id") == "payment"),
                    {},
                ) if isinstance(nodes_value, list) else {}
                mode = payment_node.get("paymentMode") or payment_node.get("payment_mode") or "auto"
                primary_text = node.get("buttonText") or node.get("button_text") or "Продолжить"
                secondary_text = node.get("buttonText2") or node.get("button_text2") or "Связаться с менеджером"
                manager_url = build_manager_deep_link(
                    payment_node.get("managerUrl") or payment_node.get("manager_url"),
                    payment_node.get("managerText") or payment_node.get("manager_text"),
                )
                if is_max:
                    content = node.get("content") or ""
                    if isinstance(content, dict):
                        content = content.get("text", "")
                    buttons = []
                    if mode != "application":
                        buttons.append([_callback(primary_text, "tariffs")])
                    if manager_url and mode in ("application", "hybrid"):
                        buttons.append([_link(secondary_text if mode == "hybrid" else primary_text, manager_url)])
                    await bot.send_message(task.lead.telegram_id, _plain_text(content), buttons=buttons)
                else:
                    await send_funnel_node_message(
                        bot,
                        task.lead.telegram_id,
                        node,
                        reply_markup=user_funnel_action_keyboard(
                            mode, primary_text, secondary_text, manager_url
                        ),
                    )
                await create_reminder(
                    bot_id=bot_id, lead_id=task.lead.id, step_just_sent=step_id
                )
                results.append({task.id: "success"})
            else:
                results.append({task.id: "delete"})

        except TelegramForbiddenError:
            logger.info(
                f"🚫 Бот {bot_id} заблокирован пользователем {task.lead.telegram_id}. Удаляем задачу."
            )
            results.append({task.id: "delete"})

        except TelegramBadRequest as e:
            logger.warning(
                f"⚠️ Кривая ошибка запроса (чат удален или битый медиафайл): {e}"
            )
            results.append({task.id: "delete"})

        except TelegramRetryAfter as e:
            logger.warning(
                f"⏳ Флуд-лимит у бота {bot_id} (ждать {e.retry_after} сек). Прерываем оставшиеся задачи бота."
            )
            results.append({task.id: "keep_for_retry"})
            idx = tasks.index(task)
            for remaining in tasks[idx + 1:]:
                results.append({remaining.id: "keep_for_retry"})
            break

        except TelegramAPIError as e:
            logger.warning(
                f"⏳ Временный сбой API у бота {bot_id}. Ошибка: {e}"
            )
            results.append({task.id: "keep_for_retry"})

        except Exception as e:
            logger.error(f"❌ Непредвиденная ошибка у бота {bot_id}: {e}")
            results.append({task.id: "keep_for_retry"})

        finally:
            await asyncio.sleep(0.05)

    return results


async def expire_chat_access_grants_job():
    """Отзыв доступа в каналы при окончании срока подписки лида."""
    from database.requests.chat_access_rq import (
        get_expired_chat_access_grants,
        mark_chat_access_grant_revoked,
    )
    from database.requests.client_payment_rq import get_client_payment
    from database.requests.bot_rq import get_bot_by_id

    grants = await get_expired_chat_access_grants(limit=50)
    if not grants:
        return

    now = datetime.now(timezone.utc)
    semaphore = asyncio.Semaphore(5)

    async def _process_expired_grant(grant):
        async with semaphore:
            try:
                # If grant expires_at was renewed and is now in the future, skip
                if grant.invite_link.startswith("max:"):
                    from services.max_access import revoke_max_grant
                    await revoke_max_grant(grant)
                    return
                if grant.expires_at and grant.expires_at > now:
                    return

                payment = await get_client_payment(grant.client_payment_id)
                tariff_name = "Тариф"
                if payment and payment.tariff_snapshot:
                    tariff_name = payment.tariff_snapshot.get("name") or "Тариф"

                bot_config = await get_bot_by_id(grant.bot_id)
                if not bot_config:
                    await mark_chat_access_grant_revoked(grant.id)
                    return

                token = crypto.decrypt(bot_config.bot_token_enc)
                bot = Bot(
                    token=token,
                    session=shared_scheduler_session,
                    default=DefaultBotProperties(parse_mode=ParseMode.HTML),
                )

                lead = payment.lead if payment else None
                if not lead:
                    async with async_session() as session:
                        lead = await session.get(Lead, grant.lead_id)

                if lead:
                    try:
                        target_chat_id = int(grant.chat_id)
                    except (ValueError, TypeError):
                        target_chat_id = grant.chat_id

                    try:
                        await bot.ban_chat_member(
                            chat_id=target_chat_id,
                            user_id=lead.telegram_id,
                            until_date=60,
                        )
                        await bot.unban_chat_member(
                            chat_id=target_chat_id,
                            user_id=lead.telegram_id,
                            only_if_banned=True,
                        )
                    except Exception as exc:
                        logger.warning(
                            "Не удалось исключить пользователя %s из чата %s: %s",
                            lead.telegram_id,
                            grant.chat_id,
                            exc,
                        )

                    try:
                        await bot.send_message(
                            chat_id=lead.telegram_id,
                            text=(
                                f"⌛️ <b>Срок действия вашей подписки на «{escape(str(tariff_name))}» истёк.</b>\n"
                                "Доступ к закрытому каналу приостановлен. Чтобы возобновить доступ, вы можете оформить подписку заново в меню бота."
                            ),
                        )
                    except Exception as exc:
                        logger.warning(
                            "Не удалось отправить уведомление об окончании подписки %s: %s",
                            lead.telegram_id,
                            exc,
                        )

                await mark_chat_access_grant_revoked(grant.id)
                logger.info(
                    "Отозван доступ по истекшей подписке: grant_id=%s, bot_id=%s, lead=%s",
                    grant.id,
                    grant.bot_id,
                    lead.telegram_id if lead else grant.lead_id,
                )
            except Exception as e:
                logger.error("Ошибка при отзыве гранта %s: %s", grant.id, e)

    await asyncio.gather(*[_process_expired_grant(g) for g in grants])


async def renew_client_recurring_subscriptions_job():
    """Собственный планировщик списаний рекуррентных подписок клиентов (Prodamus и YooKassa)."""
    try:
        from database.requests.subscription_rq import get_due_subscriptions
        from services.recurring_charge import execute_recurring_charge

        due_subs = await get_due_subscriptions(limit=50)
        if not due_subs:
            return

        logger.info("⏳ Найдено %s рекуррентных подписок клиентов, подлежащих продлению.", len(due_subs))
        for sub in due_subs:
            try:
                success, msg = await execute_recurring_charge(sub, manual=False)
                logger.info("Автосписание подписки %s: success=%s, msg=%s", sub.id, success, msg)
            except Exception as exc:
                logger.exception("Ошибка при автосписании подписки %s: %s", sub.id, exc)
    except Exception as exc:
        logger.exception("Ошибка в джобе renew_client_recurring_subscriptions_job: %s", exc)


def apscheduler_listener(event):
    scheduler_runtime[event.job_id] = {
        "last_finished_at": datetime.now(timezone.utc).isoformat(),
        "last_error": str(event.exception) if event.exception else None,
    }
    if event.exception:
        logger.error(f"❌ Задача '{event.job_id}' упала с ошибкой: {event.exception}")
    else:
        logger.info(f"⚡ Задача '{event.job_id}' успешно выполнена.")


def start_scheduler():
    if scheduler.running:
        logger.info("⏳ Планировщик уже запущен.")
        return
    scheduler.add_listener(apscheduler_listener, EVENT_JOB_EXECUTED | EVENT_JOB_ERROR)
    scheduler.add_job(
        check_reminders_job,
        trigger="interval",
        seconds=10,
        max_instances=1,
        coalesce=True,
        id="bot-reminders",
        replace_existing=True,
    )
    scheduler.add_job(
        renew_pro_subscriptions_job,
        trigger="interval",
        minutes=15,
        max_instances=1,
        coalesce=True,
        id="pro-renewals",
        replace_existing=True,
    )
    scheduler.add_job(billing_maintenance_job, "interval", minutes=2, max_instances=1,
                      coalesce=True, id="billing-maintenance", replace_existing=True)
    scheduler.add_job(
        renew_bot_subscriptions_job,
        trigger="interval",
        minutes=15,
        max_instances=1,
        coalesce=True,
        id="bot-subscription-renewals",
        replace_existing=True,
    )
    scheduler.add_job(
        expire_bot_subscriptions_job,
        trigger="interval",
        minutes=5,
        max_instances=1,
        coalesce=True,
        id="bot-subscription-expiry",
        replace_existing=True,
    )
    scheduler.add_job(
        expire_account_subscription_bots_job,
        trigger="interval",
        minutes=5,
        max_instances=1,
        coalesce=True,
        id="account-subscription-expiry",
        replace_existing=True,
    )
    scheduler.add_job(
        resume_subscription_bots_job,
        trigger="interval",
        seconds=30,
        max_instances=1,
        coalesce=True,
        id="account-subscription-resume",
        replace_existing=True,
    )
    scheduler.add_job(
        reconcile_published_bot_webhooks_job,
        trigger="interval",
        minutes=2,
        next_run_time=datetime.now(timezone.utc),
        max_instances=1,
        coalesce=True,
        id="published-bot-webhook-health",
        replace_existing=True,
    )
    scheduler.add_job(
        retry_client_payment_fulfillments_job,
        trigger="interval",
        seconds=60,
        max_instances=1,
        coalesce=True,
        id="client-payment-fulfillment",
        replace_existing=True,
    )
    scheduler.add_job(
        reconcile_pending_yookassa_payments_job,
        trigger="interval",
        seconds=60,
        max_instances=1,
        coalesce=True,
        id="client-yookassa-payment-reconciliation",
        replace_existing=True,
    )
    scheduler.add_job(
        expire_chat_access_grants_job,
        trigger="interval",
        minutes=2,
        max_instances=1,
        coalesce=True,
        id="chat-access-grant-expiry",
        replace_existing=True,
    )
    scheduler.add_job(
        process_broadcasts_job,
        trigger="interval",
        seconds=10,
        max_instances=1,
        coalesce=True,
        id="broadcast-queue",
        replace_existing=True,
    )
    scheduler.add_job(
        prune_broadcast_history_job,
        trigger="interval",
        hours=6,
        max_instances=1,
        coalesce=True,
        id="broadcast-history-prune",
        replace_existing=True,
    )
    scheduler.add_job(
        renew_client_recurring_subscriptions_job,
        trigger="interval",
        minutes=5,
        max_instances=1,
        coalesce=True,
        id="client-subscription-renewal",
        replace_existing=True,
    )
    scheduler.start()
    logger.info("⏳ Планировщик успешно запущен и следит за дожимами!")


def get_scheduler_health() -> dict:
    """Return the scheduler state for this application process only."""
    jobs = []
    for job in scheduler.get_jobs():
        runtime = scheduler_runtime.get(job.id, {})
        jobs.append(
            {
                "id": job.id,
                "next_run_at": job.next_run_time.isoformat() if job.next_run_time else None,
                "last_finished_at": runtime.get("last_finished_at"),
                "last_error": runtime.get("last_error"),
            }
        )
    return {"running": scheduler.running, "jobs": jobs}


async def stop_scheduler():
    if scheduler.running:
        scheduler.shutdown(wait=False)
    try:
        await asyncio.wait_for(shared_scheduler_session.close(), timeout=1.5)
    except Exception as e:
        logger.warning(f"Ошибка при закрытии shared_scheduler_session: {e}")
    logger.info("🛑 APScheduler и его сессия успешно остановлены.")
