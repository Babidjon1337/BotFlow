"""Database requests for client recurring subscriptions and payment attempts."""

from datetime import datetime, timezone, timedelta
from decimal import Decimal
import logging
from typing import Optional, Sequence
import uuid

from sqlalchemy import and_, desc, func, select
from sqlalchemy.orm import aliased, selectinload

from database.models import (
    async_session,
    BotConfig,
    ChatAccessGrant,
    ClientPayment,
    Lead,
    PaymentAttempt,
    Subscription,
)
from database.requests.chat_access_rq import compute_recurring_period_delta
from database.requests.recurring_identity_rq import (
    RECURRING_HOLD,
    different_identity_contract,
    has_identity_contract,
    lock_recurring_bot,
)

logger = logging.getLogger(__name__)


async def create_subscription_from_payment(
    payment: ClientPayment,
    binding_id: Optional[str] = None,
    subscription_id: Optional[str] = None,
) -> Optional[Subscription]:
    """Register one recurring contract; never rewrite a different paid receipt or grant."""
    async with async_session() as session:
        if not await lock_recurring_bot(session, payment.bot_id):
            return None
        current = await session.get(ClientPayment, payment.id, with_for_update=True)
        if not current or current.status != "succeeded" or current.bot_id != payment.bot_id:
            return None
        payment = current  # use the verified, locked payment, not the stale webhook object
        snapshot = payment.tariff_snapshot or {}
        if (
            not {"recurring", "subscription"}.intersection(
                (snapshot.get("payment_type"), snapshot.get("paymentType"))
            )
            or snapshot.get("is_recurring_renewal")
            or snapshot.get("subscription_terminated_at")
            or snapshot.get("auto_renew") is False
        ):
            return None

        lead_telegram_id = await session.scalar(
            select(Lead.telegram_id).where(Lead.id == payment.lead_id, Lead.bot_id == payment.bot_id)
        )
        if lead_telegram_id is None or not payment.tariff_id or not payment.tariff_id.strip():
            return None

        effective_binding = binding_id or (payment.provider_payment_id if payment.provider == "prodamus" else None)
        # Replay the exact payment idempotently without re-pointing anyone's contract.
        exact = await session.scalar(select(Subscription).where(
            Subscription.bot_id == payment.bot_id,
            Subscription.lead_id == payment.lead_id,
            Subscription.tariff_id == payment.tariff_id,
            Subscription.initial_payment_id == payment.id,
        ).order_by(Subscription.created_at.desc()).limit(1).with_for_update(of=Subscription))
        if exact is not None:
            if (
                exact.status in ("active", "past_due") and not exact.provider_payment_method_id
                and effective_binding and (exact.tariff_snapshot or {}).get("auto_renew", True) is True
            ):
                exact.provider_payment_method_id = effective_binding
                await session.commit()
                await session.refresh(exact)
            return exact

        if await has_identity_contract(
            session, bot_id=payment.bot_id, lead_id=payment.lead_id, tariff_id=payment.tariff_id,
        ):
            # An already verified second purchase still gets its own receipt and access.
            # No second auto-renewal is created and the first contract is not modified.
            payment.tariff_snapshot = {**snapshot, "auto_renew": False, "duplicate_recurring_registration": True}
            await session.commit()
            logger.warning("Paid recurring purchase recorded without duplicate auto-renewal (bot_id=%s)", payment.bot_id)
            return None

        period = (
            snapshot.get("recurring_period") or snapshot.get("recurringPeriod")
            or snapshot.get("billing_period") or snapshot.get("billingPeriod")
        )
        paid_time = payment.paid_at or payment.created_at or datetime.now(timezone.utc)
        next_charge = paid_time + compute_recurring_period_delta(period)

        new_sub = Subscription(
            bot_id=payment.bot_id,
            lead_id=payment.lead_id,
            user_id=lead_telegram_id,
            tariff_id=payment.tariff_id,
            tariff_snapshot=snapshot,
            initial_payment_id=payment.id,
            provider=payment.provider,
            provider_subscription_id=subscription_id or (payment.provider_payment_id if payment.provider == "prodamus" else None),
            provider_payment_method_id=effective_binding,
            status="active",
            amount=payment.amount,
            currency=payment.currency,
            next_charge_at=next_charge,
            last_charge_at=paid_time,
            retry_count=0,
        )
        session.add(new_sub)
        await session.commit()
        await session.refresh(new_sub)
        logger.info("Создана новая рекуррентная подписка %s (lead_id=%s, next_charge=%s)", new_sub.id, payment.lead_id, next_charge)
        return new_sub


async def get_due_subscriptions(limit: int = 50) -> list[Subscription]:
    """Retrieve active subscriptions whose next_charge_at <= now and auto_renew is enabled."""
    now = datetime.now(timezone.utc)
    current_lead = aliased(Lead)
    async with async_session() as session:
        result = await session.scalars(
            select(Subscription)
            .join(current_lead, and_(current_lead.id == Subscription.lead_id, current_lead.bot_id == Subscription.bot_id))
            .options(
                selectinload(Subscription.bot),
                selectinload(Subscription.lead),
            )
            .where(
                Subscription.status.in_(["active", "past_due"]),
                Subscription.next_charge_at <= now,
                ~different_identity_contract(current_lead),
                ~select(PaymentAttempt.id).where(
                    PaymentAttempt.subscription_id == Subscription.id,
                    PaymentAttempt.status == "pending",
                ).exists(),
            )
            .order_by(Subscription.next_charge_at.asc())
            .limit(limit)
        )
        due = list(result.all())
        # Filter by auto_renew flag in tariff_snapshot
        valid = [
            s for s in due
            if (s.tariff_snapshot or {}).get("auto_renew", True) is not False
        ]
        return valid


async def get_subscription_by_id(subscription_id: uuid.UUID | str) -> Optional[Subscription]:
    """Get subscription by UUID."""
    try:
        sub_uuid = uuid.UUID(str(subscription_id))
    except (ValueError, TypeError):
        return None
    async with async_session() as session:
        return await session.scalar(
            select(Subscription)
            .options(
                selectinload(Subscription.bot),
                selectinload(Subscription.lead),
                selectinload(Subscription.attempts),
            )
            .where(Subscription.id == sub_uuid)
        )


async def create_payment_attempt(
    subscription_id: uuid.UUID,
    provider: str,
    amount: Decimal,
    currency: str,
    idempotency_key: str,
    *,
    manual: bool = False,
    expected_next_charge_at: datetime | None = None,
    expected_retry_count: int | None = None,
) -> PaymentAttempt:
    """Create a pending payment attempt record with unique idempotency key."""
    async with async_session() as session:
        bot_id = await session.scalar(select(Subscription.bot_id).where(Subscription.id == subscription_id))
        if bot_id is None or not await lock_recurring_bot(session, bot_id):
            raise ValueError("Подписка не найдена.")
        sub = await session.get(Subscription, subscription_id, with_for_update=True)
        allowed_statuses = {"active", "past_due", "failed"} if manual else {"active", "past_due"}
        if not sub or sub.status not in allowed_statuses:
            raise ValueError("Подписка не допускает повторного списания.")
        if (sub.tariff_snapshot or {}).get("auto_renew", True) is not True:
            raise ValueError("Автопродление отключено.")
        now = datetime.now(timezone.utc)
        due = sub.next_charge_at
        if due is not None and due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        expected = expected_next_charge_at
        if expected is not None and expected.tzinfo is None:
            expected = expected.replace(tzinfo=timezone.utc)
        if (
            due is None or due > now
            or (expected is not None and due != expected)
            or (expected_retry_count is not None and sub.retry_count != expected_retry_count)
            or sub.provider != provider or sub.amount != amount or sub.currency != currency
        ):
            raise ValueError("Дата или условия списания изменились.")
        if await has_identity_contract(
            session, bot_id=sub.bot_id, lead_id=sub.lead_id, tariff_id=sub.tariff_id, exclude_id=sub.id,
        ):
            raise ValueError(RECURRING_HOLD)
        outstanding = await session.scalar(select(PaymentAttempt.id).where(
            PaymentAttempt.subscription_id == subscription_id,
            PaymentAttempt.status == "pending",
        ).limit(1))
        if outstanding is not None:
            raise ValueError("Предыдущее списание ожидает подтверждения.")
        attempt = PaymentAttempt(
            subscription_id=subscription_id,
            provider=provider,
            amount=amount,
            currency=currency,
            idempotency_key=idempotency_key,
            status="pending",
        )
        session.add(attempt)
        await session.commit()
        await session.refresh(attempt)
        return attempt


async def record_pending_attempt(attempt_id: uuid.UUID, provider_payment_id: str | None) -> None:
    async with async_session() as session:
        attempt = await session.get(PaymentAttempt, attempt_id, with_for_update=True)
        if not attempt or attempt.status != "pending":
            return
        if provider_payment_id:
            if attempt.provider_payment_id not in (None, provider_payment_id):
                raise ValueError("Provider payment ID conflicts with the local attempt")
            attempt.provider_payment_id = provider_payment_id
        sub = await session.get(Subscription, attempt.subscription_id, with_for_update=True)
        if sub and sub.status not in ("canceled", "terminated"):
            sub.last_error = "Списание ожидает подтверждения провайдера; повторное списание заблокировано."
        await session.commit()


async def get_recurring_attempt_by_order(order_key: str) -> PaymentAttempt | None:
    async with async_session() as session:
        return await session.scalar(select(PaymentAttempt).where(
            PaymentAttempt.idempotency_key == order_key,
            PaymentAttempt.provider == "prodamus",
        ))


async def mark_payment_attempt_success(
    attempt_id: uuid.UUID,
    provider_payment_id: Optional[str] = None,
    *,
    expected_subscription_id: uuid.UUID | None = None,
    expected_bot_id: int | None = None,
    expected_amount: Decimal | None = None,
    expected_currency: str | None = None,
    expected_provider: str | None = None,
) -> tuple[PaymentAttempt, Subscription, ClientPayment]:
    """Persist a successful renewal, its ledger row, and next billing date atomically."""
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        attempt = await session.scalar(
            select(PaymentAttempt)
            .where(PaymentAttempt.id == attempt_id)
            .with_for_update(of=PaymentAttempt)
        )
        if not attempt:
            raise ValueError(f"PaymentAttempt {attempt_id} not found")
        sub = await session.get(Subscription, attempt.subscription_id, with_for_update=True)
        if not sub:
            raise ValueError(f"Subscription {attempt.subscription_id} not found")

        if (
            (expected_subscription_id is not None and sub.id != expected_subscription_id)
            or (expected_bot_id is not None and sub.bot_id != expected_bot_id)
            or (expected_amount is not None and attempt.amount != expected_amount)
            or (expected_currency is not None and attempt.currency != expected_currency)
            or attempt.provider != sub.provider
            or (expected_provider is not None and attempt.provider != expected_provider)
        ):
            raise ValueError("Verified recurring payment does not match the local attempt")

        if attempt.provider_payment_id and provider_payment_id and attempt.provider_payment_id != provider_payment_id:
            raise ValueError("Provider payment ID conflicts with the local attempt")

        ledger_key = f"renewal-{attempt.id}"
        ledger = await session.scalar(
            select(ClientPayment).where(ClientPayment.idempotence_key == ledger_key)
        )
        initial_payment_id = getattr(sub, "initial_payment_id", None)
        if ledger is None:
            ledger_snapshot = dict(sub.tariff_snapshot or {})
            ledger_snapshot["is_recurring_renewal"] = True
            if initial_payment_id:
                ledger_snapshot["initial_subscription_payment_id"] = str(initial_payment_id)
            max_delivery = (
                sub.status != "terminated"
                and getattr(await session.get(BotConfig, sub.bot_id), "platform", None) == "max"
            )
            payment_time = attempt.paid_at or now
            ledger = ClientPayment(
                bot_id=sub.bot_id,
                lead_id=sub.lead_id,
                tariff_id=str(sub.tariff_id or "subscription"),
                tariff_snapshot=ledger_snapshot,
                amount=attempt.amount,
                currency=attempt.currency,
                provider=attempt.provider,
                provider_payment_id=provider_payment_id,
                idempotence_key=ledger_key,
                status="succeeded",
                paid_at=payment_time,
                created_at=payment_time,
                fulfillment_status="pending" if max_delivery else "succeeded",
                fulfilled_at=None if max_delivery else payment_time,
                owner_notification_status="pending",
            )
            session.add(ledger)
            await session.flush()
        elif ledger.provider_payment_id and provider_payment_id and ledger.provider_payment_id != provider_payment_id:
            raise ValueError("Provider payment ID conflicts with the renewal ledger")
        elif not ledger.provider_payment_id and provider_payment_id:
            ledger.provider_payment_id = provider_payment_id

        already_succeeded = attempt.status == "succeeded"

        attempt.status = "succeeded"
        attempt.paid_at = attempt.paid_at or now
        if provider_payment_id:
            attempt.provider_payment_id = provider_payment_id

        if not already_succeeded and sub.status != "terminated":
            period = (
                sub.tariff_snapshot.get("recurring_period")
                or sub.tariff_snapshot.get("recurringPeriod")
                or sub.tariff_snapshot.get("billing_period")
                or sub.tariff_snapshot.get("billingPeriod")
            )
            delta = compute_recurring_period_delta(period)
            # A signed webhook and an immediate provider response can race.
            # Extend paid-through once, within the same locked transaction.
            config = await session.get(BotConfig, sub.bot_id) if initial_payment_id else None
            if config is not None and config.platform != "max":
                initial = await session.get(ClientPayment, initial_payment_id)
                if initial and not (initial.tariff_snapshot or {}).get("subscription_terminated_at"):
                    grants = await session.scalars(select(ChatAccessGrant).where(
                        ChatAccessGrant.client_payment_id == initial_payment_id,
                        ChatAccessGrant.status.in_(("issued", "active", "expired")),
                        ChatAccessGrant.expires_at.is_not(None),
                    ).with_for_update(of=ChatAccessGrant))
                    for grant in grants.all():
                        end = grant.expires_at
                        if end.tzinfo is None:
                            end = end.replace(tzinfo=timezone.utc)
                        # Only known natural expiration can be restored.
                        # Legacy/manual "revoked" grants never qualify.
                        if grant.status == "expired":
                            grant.status = "issued"
                            grant.joined_at = None
                        grant.expires_at = max(end, now) + delta
            sub.last_charge_at = now
            sub.next_charge_at = now + delta
            sub.retry_count = 0
            if sub.status != "canceled":
                sub.status = "active"
                sub.last_error = None

        await session.commit()
        await session.refresh(attempt)
        await session.refresh(sub)
        await session.refresh(ledger)
        return attempt, sub, ledger


async def mark_payment_attempt_failed(
    attempt_id: uuid.UUID,
    error_code: Optional[str] = None,
    error_message: Optional[str] = None,
    max_retries: int = 3,
    *,
    expected_subscription_id: uuid.UUID | None = None,
    expected_bot_id: int | None = None,
    expected_amount: Decimal | None = None,
    expected_currency: str | None = None,
    provider_payment_id: str | None = None,
    expected_provider: str | None = None,
) -> tuple[PaymentAttempt, Subscription]:
    """Mark attempt failed and apply retry policy to subscription."""
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        attempt = await session.get(PaymentAttempt, attempt_id, with_for_update=True)
        if not attempt:
            raise ValueError(f"PaymentAttempt {attempt_id} not found")
        sub = await session.get(Subscription, attempt.subscription_id, with_for_update=True)
        if not sub:
            raise ValueError(f"Subscription {attempt.subscription_id} not found")

        if (
            (expected_subscription_id is not None and sub.id != expected_subscription_id)
            or (expected_bot_id is not None and sub.bot_id != expected_bot_id)
            or (expected_amount is not None and attempt.amount != expected_amount)
            or (expected_currency is not None and attempt.currency != expected_currency)
            or (provider_payment_id and attempt.provider_payment_id not in (None, provider_payment_id))
            or attempt.provider != sub.provider
            or (expected_provider is not None and attempt.provider != expected_provider)
        ):
            raise ValueError("Verified recurring failure does not match the local attempt")
        if attempt.status in ("succeeded", "failed"):
            return attempt, sub
        if provider_payment_id:
            attempt.provider_payment_id = provider_payment_id
        attempt.status = "failed"
        attempt.error_code = error_code
        attempt.error_message = error_message

        if sub.status in ("canceled", "terminated"):
            await session.commit()
            await session.refresh(attempt)
            await session.refresh(sub)
            return attempt, sub

        sub.retry_count += 1
        sub.last_error = f"{error_code}: {error_message}" if error_code else error_message

        if sub.retry_count < max_retries:
            sub.status = "past_due"
            # Exponential or 1-day retry policy: retry 1 -> +1 day, retry 2 -> +2 days
            retry_days = 1 if sub.retry_count == 1 else 2
            sub.next_charge_at = now + timedelta(days=retry_days)
            logger.warning(
                "Платёж по подписке %s не удался (попытка %s/%s). Следующая попытка через %s дн.",
                sub.id, sub.retry_count, max_retries, retry_days
            )
        else:
            sub.status = "failed"
            sub.failed_at = now
            logger.error("Подписка %s переведена в failed после %s неудачных попыток.", sub.id, sub.retry_count)

        await session.commit()
        await session.refresh(attempt)
        await session.refresh(sub)
        return attempt, sub


async def cancel_subscription(
    subscription_id: uuid.UUID | str,
    reason: str = "User or admin canceled",
) -> Optional[Subscription]:
    """Mark a subscription canceled."""
    try:
        sub_uuid = uuid.UUID(str(subscription_id))
    except (ValueError, TypeError):
        return None

    now = datetime.now(timezone.utc)
    async with async_session() as session:
        sub = await session.get(Subscription, sub_uuid, with_for_update=True)
        if not sub or sub.status == "terminated":
            return None
        sub.status = "canceled"
        sub.canceled_at = now
        sub.last_error = f"Отменено: {reason}"
        snapshot = dict(sub.tariff_snapshot or {})
        snapshot["auto_renew"] = False
        snapshot["auto_renew_cancelled_at"] = now.isoformat()
        sub.tariff_snapshot = snapshot
        await session.commit()
        await session.refresh(sub)
        return sub


async def list_subscriptions_for_admin(
    status: Optional[str] = None,
    page: int = 1,
    limit: int = 25,
) -> tuple[list[dict], int]:
    """Retrieve paginated subscriptions with relations for admin dashboard."""
    async with async_session() as session:
        query = select(Subscription).options(
            selectinload(Subscription.bot),
            selectinload(Subscription.lead),
            selectinload(Subscription.attempts),
        )
        if status:
            query = query.where(Subscription.status == status)

        count_query = select(func.count()).select_from(query.subquery())
        total = await session.scalar(count_query) or 0

        offset = (page - 1) * limit
        items = (
            await session.scalars(
                query.order_by(desc(Subscription.created_at)).offset(offset).limit(limit)
            )
        ).all()

        results = []
        for s in items:
            tariff_title = (
                s.tariff_snapshot.get("name")
                or s.tariff_snapshot.get("title")
                or "Тариф"
            )
            bot_name = s.bot.display_name if s.bot else f"Bot {s.bot_id}"
            user_title = (
                f"@{s.lead.username}" if s.lead and s.lead.username
                else (s.lead.first_name if s.lead and s.lead.first_name else str(s.user_id or "—"))
            )
            results.append({
                "id": str(s.id),
                "bot_id": s.bot_id,
                "bot_name": bot_name,
                "lead_id": s.lead_id,
                "user_id": s.user_id,
                "user_name": user_title,
                "tariff_id": s.tariff_id,
                "tariff_name": tariff_title,
                "provider": s.provider,
                "provider_subscription_id": s.provider_subscription_id,
                "provider_payment_method_id": s.provider_payment_method_id,
                "status": s.status,
                "amount": float(s.amount),
                "currency": s.currency,
                "next_charge_at": s.next_charge_at.isoformat() if s.next_charge_at else None,
                "last_charge_at": s.last_charge_at.isoformat() if s.last_charge_at else None,
                "retry_count": s.retry_count,
                "failed_at": s.failed_at.isoformat() if s.failed_at else None,
                "canceled_at": s.canceled_at.isoformat() if s.canceled_at else None,
                "last_error": s.last_error,
                "created_at": s.created_at.isoformat(),
                "attempts_count": len(s.attempts),
            })

        return results, total


async def list_subscriptions_by_bot(
    bot_id: int,
    page: int = 1,
    limit: int = 50,
) -> tuple[list[dict], int]:
    """Retrieve subscriptions belonging to a specific bot."""
    async with async_session() as session:
        query = select(Subscription).options(
            selectinload(Subscription.lead),
            selectinload(Subscription.attempts),
        ).where(Subscription.bot_id == bot_id)

        total = await session.scalar(select(func.count()).select_from(query.subquery())) or 0
        offset = (page - 1) * limit
        items = (
            await session.scalars(
                query.order_by(desc(Subscription.created_at)).offset(offset).limit(limit)
            )
        ).all()

        results = []
        for s in items:
            tariff_title = (
                s.tariff_snapshot.get("name")
                or s.tariff_snapshot.get("title")
                or "Тариф"
            )
            user_title = (
                f"@{s.lead.username}" if s.lead and s.lead.username
                else (s.lead.first_name if s.lead and s.lead.first_name else str(s.user_id or "—"))
            )
            results.append({
                "id": str(s.id),
                "lead_id": s.lead_id,
                "user_id": s.user_id,
                "user_name": user_title,
                "tariff_id": s.tariff_id,
                "tariff_name": tariff_title,
                "provider": s.provider,
                "status": s.status,
                "amount": float(s.amount),
                "currency": s.currency,
                "next_charge_at": s.next_charge_at.isoformat() if s.next_charge_at else None,
                "last_charge_at": s.last_charge_at.isoformat() if s.last_charge_at else None,
                "retry_count": s.retry_count,
                "last_error": s.last_error,
                "created_at": s.created_at.isoformat(),
            })
        return results, total
