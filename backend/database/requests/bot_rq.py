from collections.abc import Awaitable, Callable
from typing import Optional, Any
from datetime import datetime, timezone, timedelta

from sqlalchemy import exists, or_, select, delete, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, selectinload
from database.models import (
    AdminAuditLog, BotConfig, BotSubscription, ClientPayment, SaasPayment, Subscription, User, async_session,
)
from services.bot_lifecycle import LEGACY_STATUS_BY_LIFECYCLE
from config import ADMIN_TELEGRAM_IDS


class BotPlatformConflict(Exception):
    """The messenger is fixed at creation, independent of the current credentials."""


class AdminTelegramConnectionConflict(Exception):
    """The target was connected to a different Telegram identity or is unavailable."""


class BotCashierHistoryConflict(Exception):
    """Replacing existing credentials risks previous charges, callbacks and refunds."""


def _cashier_history_query(bot_id: int):
    return select(or_(
        exists().where(ClientPayment.bot_id == bot_id,
                       or_(ClientPayment.amount > 0, ClientPayment.provider != "free")),
        exists().where(Subscription.bot_id == bot_id),
    ))


async def bot_has_cashier_history(bot_id: int) -> bool:
    async with async_session() as session:
        return bool(await session.scalar(_cashier_history_query(bot_id)))


async def get_bot_by_id(id: int) -> BotConfig | None:
    """Запрашивает конфигурацию бота по его внутреннему ID вместе с владельцем."""
    async with async_session() as session:
        return await session.scalar(
            select(BotConfig)
            .options(joinedload(BotConfig.owner))
            .where(BotConfig.id == id)
        )


async def get_published_bots_for_webhook_check() -> list[BotConfig]:
    """Return currently published bots whose Telegram webhook should be live."""
    async with async_session() as session:
        result = await session.scalars(
            select(BotConfig)
            .where(
                BotConfig.status == "active",
                or_(
                    BotConfig.lifecycle_status == "published",
                    BotConfig.lifecycle_status.is_(None),
                ),
                BotConfig.platform == "telegram",
                BotConfig.bot_token_enc.is_not(None),
                BotConfig.tg_bot_id.is_not(None),
            )
            .order_by(BotConfig.id)
        )
        return list(result.all())


async def get_bot_by_offer_slug(slug: str) -> BotConfig | None:
    """Бот по публичному slug оферты-файла."""
    async with async_session() as session:
        return await session.scalar(select(BotConfig).where(BotConfig.offer_slug == slug))


async def get_bot_by_tg_id(tg_bot_id: int) -> BotConfig | None:
    """Запрашивает конфигурацию бота по его Telegram ID вместе с владельцем."""
    async with async_session() as session:
        return await session.scalar(
            select(BotConfig)
            .options(joinedload(BotConfig.owner))
            .where(BotConfig.tg_bot_id == tg_bot_id)
        )


async def create_user_if_not_exists(
    telegram_id: int,
    username: str | None = None,
    *,
    refresh_username: bool = False,
) -> User:
    """Create a user and refresh the optional Telegram username from trusted auth data."""
    async with async_session() as session:
        user = await session.scalar(select(User).where(User.telegram_id == telegram_id))
        if not user:
            user = User(telegram_id=telegram_id, username=username)
            session.add(user)
            await session.commit()
            await session.refresh(user)
        elif refresh_username and username != user.username:
            user.username = username
            await session.commit()
            await session.refresh(user)
        return user


async def get_user_by_tg_id(telegram_id: int) -> User | None:
    """Получает пользователя по Telegram ID с загруженными ботами."""
    async with async_session() as session:
        return await session.scalar(
            select(User)
            .options(selectinload(User.bots))
            .where(User.telegram_id == telegram_id)
        )


async def get_user_by_id(user_id: int) -> User | None:
    """Получает пользователя по внутреннему ID в БД."""
    async with async_session() as session:
        return await session.scalar(select(User).where(User.id == user_id))


async def get_user_bots(owner_id: int) -> list[BotConfig]:
    """Возвращает список всех ботов пользователя."""
    async with async_session() as session:
        result = await session.scalars(
            select(BotConfig).where(BotConfig.owner_id == owner_id).order_by(BotConfig.id)
        )
        return list(result.all())


async def get_bot_subscription(bot_id: int) -> BotSubscription | None:
    """Return the dedicated publication subscription for one bot, if migrated."""
    async with async_session() as session:
        return await session.scalar(
            select(BotSubscription).where(BotSubscription.bot_id == bot_id)
        )


async def get_user_bot_subscriptions(owner_id: int) -> dict[int, BotSubscription]:
    """Per-bot подписки всех ботов владельца — для отдачи в /api/bots."""
    async with async_session() as session:
        result = await session.scalars(
            select(BotSubscription)
            .join(BotConfig, BotConfig.id == BotSubscription.bot_id)
            .where(BotConfig.owner_id == owner_id)
        )
        return {subscription.bot_id: subscription for subscription in result.all()}


async def get_bot_subscriptions_due_for_renewal(
    now: datetime | None = None,
    limit: int = 50,
) -> list[tuple[BotSubscription, BotConfig, User]]:
    """Подписки ботов, которым пора автосписание (метод оплаты есть у владельца)."""
    effective_now = now or datetime.now(timezone.utc)
    async with async_session() as session:
        result = await session.execute(
            select(BotSubscription, BotConfig, User)
            .join(BotConfig, BotConfig.id == BotSubscription.bot_id)
            .join(User, User.id == BotConfig.owner_id)
            .where(
                BotSubscription.status == "active",
                BotSubscription.auto_renew.is_(True),
                BotSubscription.ends_at.is_not(None),
                BotSubscription.ends_at <= effective_now,
                BotSubscription.retry_count < 3,
                BotSubscription.next_retry_at.is_not(None),
                BotSubscription.next_retry_at <= effective_now,
                ~select(SaasPayment.id).where(
                    SaasPayment.bot_id == BotConfig.id, SaasPayment.status == "pending",
                    or_(SaasPayment.yookassa_payment_id.is_not(None), SaasPayment.request_enc.is_not(None),
                        SaasPayment.created_at > effective_now - timedelta(minutes=5))
                ).exists(),
                BotConfig.status == "active",
                or_(
                    BotConfig.lifecycle_status == "published",
                    BotConfig.lifecycle_status.is_(None),
                ),
                User.subscription_payment_method_enc.is_not(None),
                BotConfig.has_lifetime_license.is_(False),
                User.is_disabled.is_(False),
                User.is_vip_permanent.is_(False),
                or_(BotConfig.platform == "max", BotConfig.bot_token_enc.is_not(None)),
                or_(User.subscription_ends_at.is_(None), User.subscription_ends_at <= effective_now),
            )
            .order_by(BotSubscription.next_retry_at.asc())
            .limit(limit)
        )
        return [(row[0], row[1], row[2]) for row in result.all()]


async def set_bot_subscription_auto_renew(
    bot_id: int, enabled: bool
) -> BotSubscription | None:
    """Включает/выключает автосписание по конкретному боту."""
    async with async_session() as session:
        subscription = await session.scalar(
            select(BotSubscription)
            .where(BotSubscription.bot_id == bot_id)
            .with_for_update(of=BotSubscription)
        )
        if not subscription:
            return None
        from database.models import AdminAuditLog
        owner = await session.scalar(select(User).join(BotConfig, BotConfig.owner_id == User.id)
                                     .where(BotConfig.id == bot_id))
        if enabled and (not owner.subscription_payment_method_enc or not subscription.ends_at
                        or subscription.ends_at <= datetime.now(timezone.utc) or not subscription.amount_rub):
            return None
        session.add(AdminAuditLog(actor_telegram_id=owner.telegram_id, action="bot_auto_renew",
                                  target_type="bot", target_id=str(bot_id),
                                  details={"enabled": enabled, "amount": subscription.amount_rub, "days": 30}))
        if not enabled:
            await session.execute(update(SaasPayment).where(
                SaasPayment.bot_id == bot_id, SaasPayment.status == "pending"
            ).values(renewal_disabled_at=datetime.now(timezone.utc)))
        subscription.auto_renew = enabled
        if not enabled:
            subscription.next_retry_at = None
            subscription.grace_until = None
        elif subscription.ends_at and subscription.ends_at > datetime.now(timezone.utc):
            subscription.next_retry_at = subscription.ends_at
            subscription.retry_count = 0
        await session.commit()
        await session.refresh(subscription)
        return subscription


async def get_expired_published_bots(
    now: datetime | None = None,
    limit: int = 50,
) -> list[BotConfig]:
    """Return only published bots whose dedicated subscription has ended.

    При включённом автосписании бот не останавливается в день окончания —
    ждём завершения грейс-периода ретраев (grace_until) или исчерпания попыток.
    """
    effective_now = now or datetime.now(timezone.utc)
    async with async_session() as session:
        result = await session.scalars(
            select(BotConfig)
            .join(BotSubscription, BotSubscription.bot_id == BotConfig.id)
            .join(User, User.id == BotConfig.owner_id)
            .where(
                BotConfig.status == "active",
                BotSubscription.status == "active",
                BotSubscription.ends_at.is_not(None),
                BotSubscription.ends_at <= effective_now,
                User.is_vip_permanent.is_(False),
                or_(User.subscription_ends_at.is_(None), User.subscription_ends_at <= effective_now),
                or_(
                    BotSubscription.auto_renew.is_(False),
                    BotSubscription.retry_count >= 3,
                    User.subscription_payment_method_enc.is_(None),
                    BotSubscription.next_retry_at.is_(None),
                    BotSubscription.ends_at <= effective_now - timedelta(days=3, minutes=30),
                ),
            )
            .limit(limit)
        )
        return list(result.all())


async def claim_expired_bot_subscription(
    bot_id: int, now: datetime | None = None
) -> bool:
    """Lease an expired subscription so a concurrent renewal wins before stop."""
    effective_now = now or datetime.now(timezone.utc)
    async with async_session() as session:
        result = await session.execute(
            update(BotSubscription)
            .where(
                BotSubscription.bot_id == bot_id,
                BotSubscription.status == "active",
                BotSubscription.ends_at.is_not(None),
                BotSubscription.ends_at <= effective_now,
            )
            .values(status="expiring")
        )
        await session.commit()
        return result.rowcount == 1


async def finalize_bot_subscription_expiry(bot_id: int) -> None:
    """Finish a claimed expiry after the linked bot has safely stopped."""
    async with async_session() as session:
        await session.execute(
            update(BotSubscription)
            .where(BotSubscription.bot_id == bot_id, BotSubscription.status == "expiring")
            .values(status="expired")
        )
        await session.commit()


async def release_bot_subscription_expiry_claim(bot_id: int) -> None:
    """Make a failed expiry attempt retryable without changing its end date."""
    async with async_session() as session:
        await session.execute(
            update(BotSubscription)
            .where(BotSubscription.bot_id == bot_id, BotSubscription.status == "expiring")
            .values(status="active")
        )
        await session.commit()


async def register_bot_config(
    owner_id: int,
    tg_bot_id: int,
    bot_token_enc: bytes,
    payment_provider: str = None,
    payment_creds_enc: bytes = None,
) -> BotConfig:
    """Регистрирует нового бота в системе (старый метод для совместимости)."""
    async with async_session() as session:
        bot = BotConfig(
            owner_id=owner_id,
            tg_bot_id=tg_bot_id,
            bot_token_enc=bot_token_enc,
            payment_provider=payment_provider,
            payment_creds_enc=payment_creds_enc,
        )
        session.add(bot)
        await session.commit()
        await session.refresh(bot)
        return bot


def new_draft_funnel() -> dict:
    """Create isolated empty scenario data for a new bot."""
    # Схема по умолчанию (пустой V2)
    return {
        "version": 2,
        "nodes": [
            {
                "id": "start",
                "step": "Старт",
                "subtitle": "Первое сообщение",
                "delay_seconds": 0,
                "kind": "message",
                "content": "",
                "button_text": "",
            }
        ],
    }


async def create_bot_config(
    owner_id: int,
    display_name: str,
    tg_bot_id: Optional[int],
    username: Optional[str],
    bot_token_enc: Optional[bytes],
    payment_provider: Optional[str] = None,
    payment_creds_enc: Optional[bytes] = None,
    offer_url: Optional[str] = None,
    offer_installments: bool = False,
    platform: str = "telegram",
) -> BotConfig:
    """Создает нового бота через конструктор API."""
    if platform not in ("telegram", "max") or (
        platform != "telegram" and (tg_bot_id is not None or bot_token_enc is not None)
    ):
        raise BotPlatformConflict("Invalid bot platform or credentials")
    async with async_session() as session:

        bot = BotConfig(
            owner_id=owner_id,
            platform=platform,
            display_name=display_name,
            tg_bot_id=tg_bot_id,
            username=username,
            bot_token_enc=bot_token_enc,
            payment_provider=payment_provider,
            payment_creds_enc=payment_creds_enc,
            offer_url=offer_url,
            offer_installments=offer_installments,
            status="draft",
            funnel_schema=new_draft_funnel(),
        )
        session.add(bot)
        await session.commit()
        await session.refresh(bot)
        return bot


async def save_admin_telegram_connection(
    *, bot_id: int, owner_id: int, tg_bot_id: int, username: str | None,
    token_enc: bytes, admin_audit: AdminAuditLog, set_webhook: Callable[[], Awaitable[None]],
) -> BotConfig | None:
    """Connect safely, or rotate the same bot's token without touching live state."""
    async with async_session() as session:
        try:
            async with session.begin():
                bot = await session.get(BotConfig, bot_id, with_for_update=True)
                if bot is None or bot.owner_id != owner_id:
                    return None
                if bot.platform != "telegram" or bot.status == "archived" or bot.lifecycle_status == "archived":
                    raise AdminTelegramConnectionConflict("Этот бот больше недоступен для подключения Telegram.")
                if bot.tg_bot_id is not None and bot.tg_bot_id != tg_bot_id:
                    raise AdminTelegramConnectionConflict("Этот токен принадлежит другому Telegram-боту.")
                if bot.tg_bot_id is None:
                    if bot.status == "active" or bot.lifecycle_status == "published":
                        raise AdminTelegramConnectionConflict("Сначала остановите бота, затем подключите Telegram.")
                    bot.media_sync_done = False
                bot.tg_bot_id = tg_bot_id
                bot.username = username
                bot.bot_token_enc = token_enc
                session.add(admin_audit)
                # Reserve the unique identity and materialize the response fields before the external call.
                await session.flush()
                await session.refresh(bot, attribute_names=["crm_users_count"])
                await set_webhook()
        except IntegrityError:
            raise AdminTelegramConnectionConflict("Этот Telegram-бот уже добавлен в систему.") from None
        return bot


async def update_bot_config(
    bot_id: int, *, expected_owner_id: int | None = None,
    admin_audit: AdminAuditLog | None = None, **kwargs: Any,
) -> BotConfig | None:
    """Обновляет поля конфигурации бота; для админской интеграции сохраняет аудит вместе с изменением."""
    async with async_session() as session:
        bot = await session.get(BotConfig, bot_id, with_for_update=True)
        if not bot or (expected_owner_id is not None and expected_owner_id != bot.owner_id):
            return None
        if admin_audit is not None and bot.status == "archived":
            return None
        if (
            admin_audit is not None and "payment_creds_enc" in kwargs
            and await session.scalar(_cashier_history_query(bot.id))
        ):
            raise BotCashierHistoryConflict
        if kwargs.pop("platform", bot.platform) != bot.platform:
            raise BotPlatformConflict("Cannot change the messenger of an existing bot")
        if bot.platform != "telegram" and (
            kwargs.get("tg_bot_id") is not None or kwargs.get("bot_token_enc") is not None
        ):
            raise BotPlatformConflict("Telegram credentials require a Telegram bot")
        for key, val in kwargs.items():
            if hasattr(bot, key):
                setattr(bot, key, val)
        if admin_audit is not None:
            session.add(admin_audit)
        await session.commit()
        await session.refresh(bot)
        return bot


async def delete_bot_config(bot_id: int) -> bool:
    """Удаляет бота из базы данных."""
    async with async_session() as session:
        bot = await session.get(BotConfig, bot_id)
        if not bot:
            return False
        await session.delete(bot)
        await session.commit()
    try:
        from services.event_bus import event_bus
        event_bus.invalidate_bot_owner_cache(bot_id)
    except Exception:
        pass
    return True


async def set_bot_status(bot_id: int, status: str) -> BotConfig | None:
    """Меняет статус бота (active/draft/archived)."""
    async with async_session() as session:
        bot = await session.get(BotConfig, bot_id)
        if not bot:
            return None
        bot.status = status
        await session.commit()
        await session.refresh(bot)
        return bot


async def set_bot_lifecycle_state(
    bot_id: int, lifecycle_status: str, pause_reason: str | None = None
) -> BotConfig | None:
    """Persist an already-validated lifecycle transition with legacy dual-write."""
    async with async_session() as session:
        bot = await session.get(BotConfig, bot_id)
        if not bot:
            return None
        if pause_reason == "manual":
            await session.execute(update(SaasPayment).where(
                SaasPayment.bot_id == bot_id, SaasPayment.status == "pending"
            ).values(launch_requested=False))
        bot.lifecycle_status = lifecycle_status
        bot.pause_reason = pause_reason
        bot.status = LEGACY_STATUS_BY_LIFECYCLE[lifecycle_status]
        await session.commit()
        await session.refresh(bot)
        return bot


async def assign_lifetime_license(bot_id: int) -> BotConfig | None:
    async with async_session() as session:
        bot = await session.get(BotConfig, bot_id)
        if not bot:
            return None
        bot.has_lifetime_license = True
        await session.commit()
        await session.refresh(bot)
        return bot


async def apply_available_free_slot_to_bot(
    user_telegram_id: int, bot_id: int
) -> BotConfig | None:
    """Применяет свободный слот к боту: если спецссылка была со сроком, активирует BotSubscription, иначе has_lifetime_license."""
    from database.models import AccessLink, AccessLinkActivation
    async with async_session() as session:
        bot = await session.get(BotConfig, bot_id)
        if not bot:
            return None
        latest_activation = await session.scalar(
            select(AccessLink)
            .join(AccessLinkActivation, AccessLinkActivation.link_id == AccessLink.id)
            .where(
                AccessLinkActivation.telegram_id == user_telegram_id,
                AccessLink.kind.in_(("free_bots", "one_bot")),
            )
            .order_by(AccessLinkActivation.activated_at.desc())
        )
        if latest_activation and not latest_activation.is_permanent and latest_activation.days:
            now_utc = datetime.now(timezone.utc)
            sub = await session.scalar(
                select(BotSubscription).where(BotSubscription.bot_id == bot.id)
            )
            if not sub:
                sub = BotSubscription(
                    bot_id=bot.id,
                    status="active",
                    starts_at=now_utc,
                    ends_at=now_utc + timedelta(days=latest_activation.days),
                    product_code=f"link_{latest_activation.days}d",
                    amount_rub=0,
                    auto_renew=False,
                )
                session.add(sub)
            else:
                sub.status = "active"
                sub.ends_at = now_utc + timedelta(days=latest_activation.days)
                sub.auto_renew = False
            await session.commit()
            return bot

        bot.has_lifetime_license = True
        await session.commit()
        await session.refresh(bot)
        return bot


async def get_expired_account_subscription_bots(
    now: datetime | None = None,
    limit: int = 50,
) -> list[BotConfig]:
    """Опубликованные платные боты владельцев с истёкшей подпиской аккаунта.

    Бесплатные (lifetime) боты и админы не трогаются: их подписка не нужна.
    """
    effective_now = now or datetime.now(timezone.utc)
    conditions = [
        BotConfig.status == "active",
        BotConfig.has_lifetime_license.is_(False),
        User.is_vip_permanent.is_(False),
        User.subscription_ends_at.is_not(None),
        User.subscription_ends_at <= effective_now,
        ~BotConfig.id.in_(
            select(BotSubscription.bot_id).where(
                BotSubscription.status == "active",
                or_(BotSubscription.ends_at.is_(None), BotSubscription.ends_at > effective_now,
                    BotSubscription.grace_until > effective_now),
            )
        ),
    ]
    if ADMIN_TELEGRAM_IDS:
        conditions.append(~User.telegram_id.in_(ADMIN_TELEGRAM_IDS))

    async with async_session() as session:
        result = await session.scalars(
            select(BotConfig)
            .join(User, User.id == BotConfig.owner_id)
            .options(joinedload(BotConfig.owner))
            .where(*conditions)
            .limit(limit)
        )
        return list(result.all())


async def get_subscription_paused_bots_to_resume(
    now: datetime | None = None,
    limit: int = 50,
) -> list[BotConfig]:
    """Боты, остановленные из-за подписки (pause_reason='subscription'), у которых
    подписка владельца снова активна — после оплаты публикация возвращается."""
    effective_now = now or datetime.now(timezone.utc)
    resume_conditions = [
        User.is_vip_permanent.is_(True),
        User.subscription_ends_at > effective_now,
        BotConfig.id.in_(
            select(BotSubscription.bot_id).where(
                BotSubscription.status == "active",
                or_(BotSubscription.ends_at.is_(None), BotSubscription.ends_at > effective_now),
            )
        ),
    ]
    if ADMIN_TELEGRAM_IDS:
        resume_conditions.append(User.telegram_id.in_(ADMIN_TELEGRAM_IDS))

    async with async_session() as session:
        result = await session.scalars(
            select(BotConfig)
            .join(User, User.id == BotConfig.owner_id)
            .options(joinedload(BotConfig.owner))
            .where(
                BotConfig.lifecycle_status == "paused",
                BotConfig.pause_reason == "subscription",
                User.is_disabled.is_(False),
                or_(*resume_conditions),
            )
            .limit(limit)
        )
        return list(result.all())


async def enforce_non_pro_bot_limits(owner_id: int) -> None:
    """After PRO ends, keep at most one licensed bot public and stop all others."""
    async with async_session() as session:
        bots = list(
            (
                await session.scalars(
                    select(BotConfig)
                    .where(
                        BotConfig.owner_id == owner_id,
                        BotConfig.status == "active",
                        ~BotConfig.id.in_(select(BotSubscription.bot_id)),
                    )
                    .order_by(BotConfig.id)
                )
            ).all()
        )
        licensed_active = [bot for bot in bots if bot.has_lifetime_license]
        keep_bot_id = licensed_active[0].id if licensed_active else None
        for bot in bots:
            if bot.id != keep_bot_id:
                bot.status = "draft"
        await session.commit()


async def update_bot_funnel(
    bot_id: int, funnel_schema: dict, funnel_complete: bool
) -> BotConfig | None:
    """Сохраняет новую схему воронки в формате V2 и флаг готовности."""
    async with async_session() as session:
        bot = await session.get(BotConfig, bot_id)
        if not bot:
            return None
        bot.funnel_schema = funnel_schema
        bot.funnel_complete = funnel_complete
        await session.commit()
        await session.refresh(bot)
        return bot


async def set_media_sync_done(bot_id: int, done: bool = True) -> None:
    """Отмечает, что владелец выполнил синхронизацию в своем боте через /start."""
    async with async_session() as session:
        bot = await session.get(BotConfig, bot_id)
        if bot:
            bot.media_sync_done = done
            await session.commit()


async def increment_bot_users_count(bot_id: int) -> None:
    """Увеличивает счетчик пользователей и проверяет блокировку токена."""
    async with async_session() as session:
        bot = await session.scalar(select(BotConfig).where(BotConfig.id == bot_id))
        if bot:
            bot.users_count += 1
            if bot.users_count >= 10 and not bot.is_token_locked:
                bot.is_token_locked = True
            await session.commit()
