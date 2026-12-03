"""Persistence operations for BotFlow's own products and subscriptions."""

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from config import SAAS_BOT_BASE_PRICE_RUB
from database.models import BotSubscription, SaasPayment, User, async_session


class SaasPaymentInvariantError(ValueError):
    """A verified provider payment does not match its immutable local order."""


def _validate_and_bind_provider_payment(
    payment: SaasPayment,
    *,
    provider_payment_id: str,
    amount: Decimal,
    currency: str,
    user_id: int,
    product: str,
) -> None:
    if (
        Decimal(payment.amount) != amount
        or payment.currency != currency
        or payment.user_id != user_id
        or payment.product != product
    ):
        raise SaasPaymentInvariantError(
            "Provider payment does not match the local order"
        )
    if payment.yookassa_payment_id not in {None, provider_payment_id}:
        raise SaasPaymentInvariantError("Provider payment ID conflicts with the local order")
    payment.yookassa_payment_id = provider_payment_id


async def get_last_paid_amount(user_id: int) -> int:
    """Сумма последнего успешного платежа подписки (для автосписания с доплатами)."""
    async with async_session() as session:
        amount = await session.scalar(
            select(SaasPayment.amount)
            .where(
                SaasPayment.user_id == user_id,
                SaasPayment.status == "succeeded",
                SaasPayment.product.in_(("pro_initial", "pro_renewal")),
            )
            .order_by(SaasPayment.paid_at.desc().nullslast())
            .limit(1)
        )
        return int(amount) if amount else SAAS_BOT_BASE_PRICE_RUB


async def create_saas_payment(
    user_id: int,
    product: str,
    amount: int,
    attempt: int = 0,
    bot_id: int | None = None,
    offer_accepted_at: datetime | None = None,
    recurring_consent_at: datetime | None = None,
) -> SaasPayment:
    async with async_session() as session:
        payment = SaasPayment(
            user_id=user_id,
            bot_id=bot_id,
            product=product,
            amount=Decimal(str(amount)),
            idempotence_key=str(uuid.uuid4()),
            attempt=attempt,
            offer_accepted_at=offer_accepted_at,
            offer_version="2026-12-03" if offer_accepted_at else None,
            recurring_consent_at=recurring_consent_at,
        )
        session.add(payment)
        await session.commit()
        await session.refresh(payment)
        return payment


async def set_saas_payment_provider_id(payment_id: uuid.UUID, provider_payment_id: str) -> None:
    async with async_session() as session:
        payment = await session.scalar(
            select(SaasPayment)
            .where(SaasPayment.id == payment_id)
            .with_for_update(of=SaasPayment)
        )
        if not payment:
            return
        if payment.yookassa_payment_id not in {None, provider_payment_id}:
            raise SaasPaymentInvariantError("Provider payment ID conflicts with the local order")
        payment.yookassa_payment_id = provider_payment_id
        await session.commit()


async def get_saas_payment_by_provider_id(provider_payment_id: str) -> SaasPayment | None:
    async with async_session() as session:
        return await session.scalar(
            select(SaasPayment)
            .options(joinedload(SaasPayment.user))
            .where(SaasPayment.yookassa_payment_id == provider_payment_id)
        )


async def has_pending_saas_payment(user_id: int, bot_id: int) -> bool:
    async with async_session() as session:
        return bool(await session.scalar(
            select(SaasPayment.id).where(
                SaasPayment.user_id == user_id,
                SaasPayment.bot_id == bot_id,
                SaasPayment.product.in_(("pro_initial", "pro_renewal")),
                SaasPayment.status == "pending",
            ).limit(1)
        ))


async def _apply_bot_subscription(
    session,
    bot_id: int,
    amount_rub: int,
    now: datetime,
    payment_method_enc: bytes | None,
) -> BotSubscription:
    """Upsert per-bot подписки по успешному платежу: +30 дней от конца периода."""
    subscription = await session.scalar(
        select(BotSubscription)
        .where(BotSubscription.bot_id == bot_id)
        .with_for_update(of=BotSubscription)
    )
    if subscription is None:
        subscription = BotSubscription(
            bot_id=bot_id,
            status="active",
            starts_at=now,
            product_code="bot_monthly",
        )
        session.add(subscription)
    period_start = max(subscription.ends_at or now, now)
    subscription.ends_at = period_start + timedelta(days=30)
    subscription.status = "active"
    subscription.amount_rub = amount_rub
    subscription.retry_count = 0
    subscription.next_retry_at = subscription.ends_at
    subscription.grace_until = None
    if payment_method_enc is not None:
        subscription.auto_renew = True
    return subscription


async def _apply_bot_renewal_failure(session, payment: SaasPayment, now: datetime) -> None:
    """Пер-бот ретраи: 3 дневные попытки, затем автосписание выключается."""
    subscription = await session.scalar(
        select(BotSubscription)
        .where(BotSubscription.bot_id == payment.bot_id)
        .with_for_update(of=BotSubscription)
    )
    if not subscription:
        return
    subscription.retry_count = max(subscription.retry_count, payment.attempt)
    if payment.attempt >= 3:
        subscription.auto_renew = False
        subscription.next_retry_at = None
        subscription.grace_until = None
    else:
        subscription.next_retry_at = now + timedelta(days=1)
        subscription.grace_until = (subscription.ends_at or now) + timedelta(days=3)


async def apply_successful_saas_payment(
    local_payment_id: uuid.UUID,
    *,
    provider_payment_id: str,
    amount: Decimal,
    currency: str,
    user_id: int,
    product: str,
    payment_method_enc: bytes | None = None,
    payment_method_title: str | None = None,
) -> tuple[bool, User | None]:
    """Apply an already verified YooKassa payment exactly once."""
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        payment = await session.scalar(
            select(SaasPayment)
            .where(SaasPayment.id == local_payment_id)
            .with_for_update(of=SaasPayment)
        )
        if not payment:
            raise SaasPaymentInvariantError("Local payment does not exist")
        _validate_and_bind_provider_payment(
            payment,
            provider_payment_id=provider_payment_id,
            amount=amount,
            currency=currency,
            user_id=user_id,
            product=product,
        )
        user = await session.scalar(
            select(User)
            .where(User.id == payment.user_id)
            .with_for_update(of=User)
        )
        if not user:
            raise SaasPaymentInvariantError("Payment user does not exist")
        if payment.status == "succeeded":
            return False, user

        payment.status = "succeeded"
        payment.paid_at = now
        if payment.product == "license":
            user.lifetime_slots += 1
        elif payment.bot_id is not None:
            # Per-bot модель: оплата продлевает подписку конкретного бота,
            # аккаунт-уровень не трогаем (legacy-подписки живут отдельно).
            await _apply_bot_subscription(
                session,
                payment.bot_id,
                int(payment.amount),
                now,
                payment_method_enc or user.subscription_payment_method_enc,
            )
            if payment_method_enc is not None and user.subscription_payment_method_enc is None:
                user.subscription_payment_method_enc = payment_method_enc
                user.subscription_payment_method_title = payment_method_title
            if payment_method_enc is not None:
                user.subscription_recurring_consent_at = payment.recurring_consent_at or payment.offer_accepted_at or user.subscription_recurring_consent_at
        else:
            period_start = max(user.subscription_ends_at or now, now)
            user.subscription_ends_at = period_start + timedelta(days=30)
            user.subscription_auto_renew = payment_method_enc is not None or user.subscription_auto_renew
            if payment_method_enc is not None:
                user.subscription_payment_method_enc = payment_method_enc
                user.subscription_payment_method_title = payment_method_title
                user.subscription_recurring_consent_at = payment.recurring_consent_at or payment.offer_accepted_at or user.subscription_recurring_consent_at
            user.subscription_retry_count = 0
            user.subscription_next_retry_at = user.subscription_ends_at
            user.subscription_grace_until = None

        await session.commit()
        return True, user


async def mark_saas_payment_failed(
    local_payment_id: uuid.UUID,
    *,
    provider_payment_id: str,
    amount: Decimal,
    currency: str,
    user_id: int,
    product: str,
) -> User | None:
    """Record a failed PRO renewal and schedule at most three daily attempts."""
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        payment = await session.scalar(
            select(SaasPayment)
            .where(SaasPayment.id == local_payment_id)
            .with_for_update(of=SaasPayment)
        )
        if not payment:
            raise SaasPaymentInvariantError("Local payment does not exist")
        _validate_and_bind_provider_payment(
            payment,
            provider_payment_id=provider_payment_id,
            amount=amount,
            currency=currency,
            user_id=user_id,
            product=product,
        )
        if payment.status == "succeeded":
            return None
        payment.status = "failed"
        user = await session.scalar(
            select(User)
            .where(User.id == payment.user_id)
            .with_for_update(of=User)
        )
        if not user:
            raise SaasPaymentInvariantError("Payment user does not exist")
        if payment.product == "pro_renewal" and payment.bot_id is not None:
            await _apply_bot_renewal_failure(session, payment, now)
        elif payment.product == "pro_renewal":
            user.subscription_retry_count = max(user.subscription_retry_count, payment.attempt)
            if payment.attempt >= 3:
                user.subscription_auto_renew = False
                user.subscription_next_retry_at = None
                user.subscription_grace_until = None
            else:
                user.subscription_next_retry_at = now + timedelta(days=1)
                user.subscription_grace_until = (user.subscription_ends_at or now) + timedelta(days=3)
        await session.commit()
        return user


async def mark_saas_payment_failed_by_id(payment_id: uuid.UUID) -> User | None:
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        payment = await session.scalar(
            select(SaasPayment)
            .where(SaasPayment.id == payment_id)
            .with_for_update(of=SaasPayment)
        )
        if not payment or payment.status == "succeeded":
            return None
        payment.status = "failed"
        user = await session.scalar(
            select(User)
            .where(User.id == payment.user_id)
            .with_for_update(of=User)
        )
        if not user:
            return None
        if payment.product == "pro_renewal" and payment.bot_id is not None:
            await _apply_bot_renewal_failure(session, payment, now)
        elif payment.product == "pro_renewal":
            user.subscription_retry_count = max(user.subscription_retry_count, payment.attempt)
            if payment.attempt >= 3:
                user.subscription_auto_renew = False
                user.subscription_next_retry_at = None
                user.subscription_grace_until = None
            else:
                user.subscription_next_retry_at = now + timedelta(days=1)
                user.subscription_grace_until = (user.subscription_ends_at or now) + timedelta(days=3)
        await session.commit()
        return user


async def get_users_due_for_subscription_renewal(limit: int = 50) -> list[User]:
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        result = await session.scalars(
            select(User).where(
                User.subscription_auto_renew.is_(True),
                User.subscription_payment_method_enc.is_not(None),
                User.subscription_next_retry_at.is_not(None),
                User.subscription_next_retry_at <= now,
                User.subscription_retry_count < 3,
            )
            .order_by(User.subscription_next_retry_at.asc())
            .limit(limit)
        )
        return list(result.all())


async def defer_subscription_retry(user_id: int) -> None:
    """Prevent another scheduler tick from creating a duplicate pending payment."""
    async with async_session() as session:
        user = await session.get(User, user_id)
        if user:
            user.subscription_next_retry_at = datetime.now(timezone.utc) + timedelta(days=1)
            await session.commit()


async def cancel_subscription_auto_renew(user_id: int) -> User | None:
    """Stop future recurring charges without shortening paid access."""
    async with async_session() as session:
        user = await session.get(User, user_id)
        if not user:
            return None
        user.subscription_auto_renew = False
        user.subscription_next_retry_at = None
        await session.commit()
        await session.refresh(user)
        return user


async def defer_bot_subscription_retry(bot_id: int) -> None:
    async with async_session() as session:
        subscription = await session.scalar(
            select(BotSubscription).where(BotSubscription.bot_id == bot_id).with_for_update()
        )
        if subscription:
            subscription.next_retry_at = datetime.now(timezone.utc) + timedelta(days=1)
            await session.commit()
