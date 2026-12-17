"""Persistence operations for individual payments made to client bots."""

import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

from fastapi.encoders import jsonable_encoder
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.orm import joinedload

from database.models import BotConfig, ClientPayment, Lead, ScheduledTask, Tariff, async_session
from database.requests.chat_access_rq import compute_recurring_period_delta
from database.requests.recurring_identity_rq import (
    RECURRING_CONFLICT,
    RecurringIdentityConflict,
    has_identity_contract,
    lock_recurring_bot,
)


class ClientPaymentInvariantError(ValueError):
    """A verified provider callback does not match its immutable local order."""


class ClientPaymentDeliveryRetryError(ValueError):
    """A paid order cannot safely be retried at the requested moment."""


class BotOverviewStats(NamedTuple):
    views: int
    clicks: int
    paid_users: int
    sales: int
    revenue: Decimal


async def get_bot_overview_stats(bot_id: int) -> BotOverviewStats:
    # Each lead contributes once to the funnel, but renewals still count as sales.
    # A single query keeps the numerator and denominator on the same audience snapshot.
    payments = (
        select(
            ClientPayment.lead_id,
            func.count(ClientPayment.id).label("sales"),
            func.sum(ClientPayment.amount).label("revenue"),
            func.count(ClientPayment.id).filter(ClientPayment.amount > 0).label("paid"),
        )
        .where(ClientPayment.bot_id == bot_id, ClientPayment.status == "succeeded")
        .group_by(ClientPayment.lead_id)
        .subquery()
    )
    async with async_session() as session:
        result = await session.execute(
            select(
                func.count(Lead.id),
                func.count(Lead.id).filter(Lead.current_step_id.not_in(("", "node_start"))),
                func.count(Lead.id).filter(payments.c.paid > 0),
                func.coalesce(func.sum(payments.c.sales), 0),
                func.coalesce(func.sum(payments.c.revenue), Decimal("0.00")),
            )
            .select_from(Lead)
            .outerjoin(payments, payments.c.lead_id == Lead.id)
            .where(Lead.bot_id == bot_id, Lead.is_archived.is_(False))
        )
        views, clicks, paid_users, sales, revenue = result.one()
        return BotOverviewStats(int(views), int(clicks), int(paid_users), int(sales), Decimal(revenue))


class BotRevenueDay(NamedTuple):
    date: date
    revenue_minor: int


class BotCardPaymentStats(NamedTuple):
    sales: int
    revenue: Decimal
    revenue_7d: tuple[BotRevenueDay, ...] | None


_MOSCOW = ZoneInfo("Europe/Moscow")


def _bot_card_revenue_window() -> tuple[datetime, tuple[date, ...], tuple[datetime, ...]]:
    as_of = datetime.now(timezone.utc)
    first_day = as_of.astimezone(_MOSCOW).date() - timedelta(days=6)
    days = tuple(first_day + timedelta(days=index) for index in range(7))
    bounds = tuple(
        datetime.combine(first_day + timedelta(days=index), time.min, tzinfo=_MOSCOW).astimezone(timezone.utc)
        for index in range(8)
    )
    return as_of, days, bounds


def empty_bot_card_revenue() -> tuple[BotRevenueDay, ...]:
    _, days, _ = _bot_card_revenue_window()
    return tuple(BotRevenueDay(day, 0) for day in days)


async def get_bulk_client_payment_stats(bot_ids: list[int]) -> dict[int, BotCardPaymentStats]:
    """All-time KPI plus seven calendar days of confirmed RUB receipts in one bulk query."""
    if not bot_ids:
        return {}

    as_of, days, bounds = _bot_card_revenue_window()
    paid_at = ClientPayment.paid_at
    money = and_(ClientPayment.currency == "RUB", ClientPayment.amount > 0)
    daily_revenue = [
        func.sum(ClientPayment.amount).filter(money, paid_at >= lower, paid_at < upper, paid_at <= as_of)
        for lower, upper in zip(bounds, bounds[1:])
    ]
    # A legacy confirmed payment without paid_at has no reliable day: do not turn it into zero
    # or guess from its invoice creation date. Refunds and archived CRM leads are filtered out.
    missing_paid_at = func.count(ClientPayment.id).filter(money, paid_at.is_(None))
    async with async_session() as session:
        result = await session.execute(
            select(
                ClientPayment.bot_id,
                func.count(ClientPayment.id),
                func.sum(ClientPayment.amount),
                missing_paid_at,
                *daily_revenue,
            )
            .join(Lead, and_(Lead.id == ClientPayment.lead_id, Lead.bot_id == ClientPayment.bot_id))
            .where(
                ClientPayment.bot_id.in_(bot_ids),
                ClientPayment.status == "succeeded",
                Lead.is_archived.is_(False),
            )
            .group_by(ClientPayment.bot_id)
        )
        stats = {}
        for bot_id, sales, revenue, undated, *amounts in result:
            series = None if undated else tuple(
                BotRevenueDay(day, int(Decimal(amount or 0) * 100))
                for day, amount in zip(days, amounts)
            )
            stats[bot_id] = BotCardPaymentStats(int(sales), Decimal(revenue or 0), series)

    empty = BotCardPaymentStats(0, Decimal("0.00"), tuple(BotRevenueDay(day, 0) for day in days))
    return {bot_id: stats.get(bot_id, empty) for bot_id in bot_ids}


async def get_chart_data(
    bot_id: int, period: str = "week"
) -> list[dict]:
    """Return daily sales and new-user counts for the last N days."""
    days = 7 if period == "week" else 30
    cutoff = datetime.now(tz=timezone.utc) - timedelta(days=days)

    async with async_session() as session:
        # Daily sales counts
        sales_result = await session.execute(
            select(
                func.date(ClientPayment.created_at).label("day"),
                func.count(ClientPayment.id).label("cnt"),
            )
            .join(Lead, Lead.id == ClientPayment.lead_id)
            .where(
                ClientPayment.bot_id == bot_id,
                ClientPayment.status == "succeeded",
                Lead.is_archived.is_(False),
                ClientPayment.created_at >= cutoff,
            )
            .group_by(func.date(ClientPayment.created_at))
            .order_by(func.date(ClientPayment.created_at))
        )
        sales_by_day: dict[str, int] = {
            str(row.day): int(row.cnt) for row in sales_result
        }

        # Daily new leads counts
        leads_result = await session.execute(
            select(
                func.date(Lead.created_at).label("day"),
                func.count(Lead.id).label("cnt"),
            )
            .where(Lead.bot_id == bot_id, Lead.is_archived.is_(False), Lead.created_at >= cutoff)
            .group_by(func.date(Lead.created_at))
            .order_by(func.date(Lead.created_at))
        )
        users_by_day: dict[str, int] = {
            str(row.day): int(row.cnt) for row in leads_result
        }

    points = []
    for i in range(days):
        day = (datetime.now(tz=timezone.utc) - timedelta(days=days - 1 - i)).date()
        key = str(day)
        label = f"{day.day:02d}.{day.month:02d}"
        points.append({"date": label, "sales": sales_by_day.get(key, 0), "users": users_by_day.get(key, 0)})
    return points


async def create_client_payment(
    *,
    bot_id: int,
    lead_id: int,
    provider: str,
    tariff: dict[str, Any],
    invoice_batch_id: uuid.UUID | None = None,
    idempotence_key: str | None = None,
) -> ClientPayment:
    amount = Decimal(str(tariff["price"])).quantize(Decimal("0.01"))
    payment = ClientPayment(
        bot_id=bot_id,
        lead_id=lead_id,
        invoice_batch_id=invoice_batch_id,
        tariff_id=str(tariff["id"]),
        # Tariff values can include Decimal fields from SQLAlchemy Numeric
        # columns; JSONB's default serializer cannot encode Decimal directly.
        tariff_snapshot=jsonable_encoder(tariff),
        amount=amount,
        provider=provider.casefold(),
        idempotence_key=idempotence_key or str(uuid.uuid4()),
    )
    async with async_session() as session:
        if idempotence_key:
            from sqlalchemy.dialects.postgresql import insert

            existing_or_new = await session.scalar(
                insert(ClientPayment)
                .values(
                    bot_id=payment.bot_id,
                    lead_id=payment.lead_id,
                    invoice_batch_id=payment.invoice_batch_id,
                    tariff_id=payment.tariff_id,
                    tariff_snapshot=payment.tariff_snapshot,
                    amount=payment.amount,
                    provider=payment.provider,
                    idempotence_key=idempotence_key,
                )
                .on_conflict_do_nothing(index_elements=[ClientPayment.idempotence_key])
                .returning(ClientPayment)
            )
            if existing_or_new is None:
                existing_or_new = await session.scalar(
                    select(ClientPayment).where(
                        ClientPayment.idempotence_key == idempotence_key
                    )
                )
            if (
                existing_or_new is None
                or existing_or_new.bot_id != bot_id
                or existing_or_new.lead_id != lead_id
                or existing_or_new.tariff_id != payment.tariff_id
                or existing_or_new.provider != payment.provider
            ):
                raise ClientPaymentInvariantError("Idempotence key conflicts with the local order")
            await session.commit()
            return existing_or_new
        session.add(payment)
        await session.commit()
        await session.refresh(payment)
        return payment


async def get_client_payment(payment_id: uuid.UUID | str) -> ClientPayment | None:
    try:
        normalized_id = uuid.UUID(str(payment_id))
    except ValueError:
        return None
    async with async_session() as session:
        return await session.scalar(
            select(ClientPayment)
            .options(
                joinedload(ClientPayment.bot).joinedload(BotConfig.owner),
                joinedload(ClientPayment.lead),
            )
            .where(ClientPayment.id == normalized_id)
        )


async def list_invoice_batch(payment: ClientPayment) -> list[ClientPayment]:
    if not payment.invoice_batch_id:
        return [payment]
    async with async_session() as session:
        rows = await session.scalars(
            select(ClientPayment)
            .where(ClientPayment.invoice_batch_id == payment.invoice_batch_id)
            .order_by(ClientPayment.created_at)
        )
        return list(rows)


async def set_client_payment_provider_id(payment_id: uuid.UUID, provider_id: str) -> None:
    async with async_session() as session:
        payment = await session.get(ClientPayment, payment_id)
        if payment and not payment.provider_payment_id:
            payment.provider_payment_id = provider_id
            await session.commit()


async def mark_client_payment_succeeded(
    *,
    payment_id: uuid.UUID | str,
    bot_id: int,
    provider: str,
    provider_payment_id: str,
    amount: Decimal,
    currency: str,
    telegram_id: int,
) -> tuple[ClientPayment, bool]:
    """Persist verified payment and lead conversion atomically and idempotently."""
    try:
        normalized_id = uuid.UUID(str(payment_id))
    except ValueError:
        raise ClientPaymentInvariantError("Client payment ID is invalid")
    async with async_session() as session:
        payment = await session.scalar(
            select(ClientPayment)
            .where(ClientPayment.id == normalized_id)
            .with_for_update(of=ClientPayment)
        )
        if not payment:
            raise ClientPaymentInvariantError("Client payment does not exist")
        if (
            payment.bot_id != bot_id
            or payment.provider != provider.casefold()
            or payment.amount != amount
            or payment.currency != currency
        ):
            raise ClientPaymentInvariantError(
                "Verified payment does not match the local order"
            )
        if payment.provider_payment_id and payment.provider_payment_id != provider_payment_id:
            is_recurring = (
                isinstance(payment.tariff_snapshot, dict)
                and (
                    payment.tariff_snapshot.get("payment_type") == "recurring"
                    or payment.tariff_snapshot.get("paymentType") == "recurring"
                )
            )
            if not is_recurring and provider.casefold() != "prodamus":
                raise ClientPaymentInvariantError(
                    "Provider payment ID conflicts with the local order"
                )

        lead = await session.scalar(
            select(Lead)
            .where(Lead.id == payment.lead_id)
            .with_for_update(of=Lead)
        )
        if not lead or lead.bot_id != bot_id or lead.telegram_id != telegram_id:
            raise ClientPaymentInvariantError(
                "Verified payer does not match the local order"
            )

        # Providers may retry their original success webhook after a refund.
        # A verified replay must never restore money, access, or renewal state.
        if payment.status == "refunded":
            return payment, False

        newly_paid = payment.status != "succeeded"
        payment.provider_payment_id = provider_payment_id
        payment.status = "succeeded"
        payment.paid_at = payment.paid_at or datetime.now(timezone.utc)
        lead.current_step_id = "node_success"
        lead.has_purchased = True
        if newly_paid and payment.tariff_id and not lead.is_archived:
            try:
                tariff_uuid = uuid.UUID(str(payment.tariff_id))
                tariff_item = await session.get(Tariff, tariff_uuid)
                if tariff_item:
                    tariff_item.total_buyers += 1
                    tariff_item.total_revenue = (tariff_item.total_revenue or Decimal("0.00")) + payment.amount
            except Exception:
                pass
        await session.execute(
            delete(ScheduledTask).where(ScheduledTask.lead_id == lead.id)
        )
        await session.commit()
        await session.refresh(payment)
        return payment, newly_paid


async def _claim_delivery_state(
    payment_id: uuid.UUID,
    *,
    status_field: str,
    attempts_field: str,
    retry_field: str,
) -> ClientPayment | None:
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        payment = await session.scalar(
            select(ClientPayment)
            .where(ClientPayment.id == payment_id)
            .with_for_update(of=ClientPayment)
        )
        if not payment or payment.status != "succeeded":
            return None
        if status_field == "fulfillment_status" and (payment.tariff_snapshot or {}).get("subscription_terminated_at"):
            return None
        status = getattr(payment, status_field)
        retry_at = getattr(payment, retry_field)
        if status == "succeeded" or (retry_at and retry_at > now):
            return None
        setattr(payment, status_field, "processing")
        setattr(payment, attempts_field, getattr(payment, attempts_field) + 1)
        setattr(payment, retry_field, now + timedelta(minutes=5))
        await session.commit()
        await session.refresh(payment)
        return payment


async def claim_client_payment_fulfillment(payment_id: uuid.UUID) -> ClientPayment | None:
    return await _claim_delivery_state(
        payment_id,
        status_field="fulfillment_status",
        attempts_field="fulfillment_attempts",
        retry_field="fulfillment_next_retry_at",
    )


async def claim_owner_payment_notification(payment_id: uuid.UUID) -> ClientPayment | None:
    return await _claim_delivery_state(
        payment_id,
        status_field="owner_notification_status",
        attempts_field="owner_notification_attempts",
        retry_field="owner_notification_next_retry_at",
    )


async def requeue_client_payment_delivery(payment_id: uuid.UUID | str) -> dict[str, bool]:
    """Make unfinished paid-order delivery eligible for one immediate retry.

    This never changes the provider payment state. A fresh ``processing`` claim is
    intentionally protected from an administrator retry, so two workers cannot
    send the same access message concurrently.
    """
    try:
        normalized_id = uuid.UUID(str(payment_id))
    except ValueError as exc:
        raise ClientPaymentDeliveryRetryError("Некорректный идентификатор операции") from exc

    now = datetime.now(timezone.utc)
    async with async_session() as session:
        payment = await session.scalar(
            select(ClientPayment)
            .where(ClientPayment.id == normalized_id)
            .with_for_update(of=ClientPayment)
        )
        if not payment or payment.status != "succeeded":
            raise ClientPaymentDeliveryRetryError(
                "Можно повторить только подтверждённую оплату."
            )

        stages = (
            ("fulfillment_status", "fulfillment_next_retry_at"),
            ("owner_notification_status", "owner_notification_next_retry_at"),
        )
        if any(
            getattr(payment, status_field) == "processing"
            and (retry_at := getattr(payment, retry_field))
            and retry_at > now
            for status_field, retry_field in stages
        ):
            raise ClientPaymentDeliveryRetryError(
                "Операция уже выполняется. Дождитесь завершения текущей попытки."
            )

        requeued_fulfillment = payment.fulfillment_status != "succeeded"
        requeued_notification = payment.owner_notification_status != "succeeded"
        if not requeued_fulfillment and not requeued_notification:
            raise ClientPaymentDeliveryRetryError("Операция уже полностью завершена.")

        if requeued_fulfillment:
            payment.fulfillment_status = "retry"
            payment.fulfillment_next_retry_at = None
        if requeued_notification:
            payment.owner_notification_status = "retry"
            payment.owner_notification_next_retry_at = None
        await session.commit()

    return {
        "fulfillment_requeued": requeued_fulfillment,
        "owner_notification_requeued": requeued_notification,
    }


async def _finish_delivery_state(
    payment_id: uuid.UUID,
    *,
    status_field: str,
    retry_field: str,
    error_field: str,
    completed_field: str,
    error: str | None,
) -> None:
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        payment = await session.scalar(
            select(ClientPayment)
            .where(ClientPayment.id == payment_id)
            .with_for_update(of=ClientPayment)
        )
        if not payment:
            return
        if error is None:
            setattr(payment, status_field, "succeeded")
            setattr(payment, retry_field, None)
            setattr(payment, error_field, None)
            setattr(payment, completed_field, now)
        else:
            attempts_field = (
                "fulfillment_attempts"
                if status_field == "fulfillment_status"
                else "owner_notification_attempts"
            )
            attempts = max(1, getattr(payment, attempts_field))
            delay_minutes = min(24 * 60, 2 ** min(attempts - 1, 10))
            setattr(payment, status_field, "retry")
            setattr(payment, retry_field, now + timedelta(minutes=delay_minutes))
            setattr(payment, error_field, error[:2000])
        await session.commit()


async def mark_client_payment_fulfilled(payment_id: uuid.UUID) -> None:
    await _finish_delivery_state(
        payment_id,
        status_field="fulfillment_status",
        retry_field="fulfillment_next_retry_at",
        error_field="fulfillment_error",
        completed_field="fulfilled_at",
        error=None,
    )


async def mark_client_payment_fulfillment_failed(
    payment_id: uuid.UUID, error: str
) -> None:
    await _finish_delivery_state(
        payment_id,
        status_field="fulfillment_status",
        retry_field="fulfillment_next_retry_at",
        error_field="fulfillment_error",
        completed_field="fulfilled_at",
        error=error,
    )


async def mark_owner_payment_notification_sent(payment_id: uuid.UUID) -> None:
    await _finish_delivery_state(
        payment_id,
        status_field="owner_notification_status",
        retry_field="owner_notification_next_retry_at",
        error_field="owner_notification_error",
        completed_field="owner_notified_at",
        error=None,
    )


async def mark_owner_payment_notification_failed(
    payment_id: uuid.UUID, error: str
) -> None:
    await _finish_delivery_state(
        payment_id,
        status_field="owner_notification_status",
        retry_field="owner_notification_next_retry_at",
        error_field="owner_notification_error",
        completed_field="owner_notified_at",
        error=error,
    )


async def get_due_client_payment_delivery_ids(limit: int = 50) -> list[uuid.UUID]:
    # Claims carry a five-minute lease; a worker can stop before acknowledging
    # either job. Select expired claims as well as jobs explicitly marked retry.
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        rows = await session.scalars(
            select(ClientPayment.id)
            .where(
                ClientPayment.status == "succeeded",
                or_(
                    and_(
                        ClientPayment.fulfillment_status.in_(("pending", "retry", "processing")),
                        ClientPayment.tariff_snapshot["subscription_terminated_at"].as_string().is_(None),
                        or_(
                            ClientPayment.fulfillment_next_retry_at.is_(None),
                            ClientPayment.fulfillment_next_retry_at <= now,
                        ),
                    ),
                    and_(
                        ClientPayment.owner_notification_status.in_(("pending", "retry", "processing")),
                        or_(
                            ClientPayment.owner_notification_next_retry_at.is_(None),
                            ClientPayment.owner_notification_next_retry_at <= now,
                        ),
                    ),
                ),
            )
            .order_by(ClientPayment.paid_at)
            .limit(limit)
        )
        return list(rows)


async def get_due_yookassa_payment_reconciliation_ids(
    limit: int = 50,
) -> list[uuid.UUID]:
    """Claim stale pending YooKassa payments for a bounded status check."""
    now = datetime.now(timezone.utc)
    checked_before = now - timedelta(minutes=5)
    created_after = now - timedelta(days=14)
    created_before = now - timedelta(seconds=45)
    async with async_session() as session:
        rows = await session.scalars(
            select(ClientPayment.id)
            .where(
                ClientPayment.status == "pending",
                ClientPayment.provider == "yookassa",
                ClientPayment.provider_payment_id.is_not(None),
                ClientPayment.created_at >= created_after,
                ClientPayment.created_at <= created_before,
                or_(
                    ClientPayment.provider_status_checked_at.is_(None),
                    ClientPayment.provider_status_checked_at <= checked_before,
                ),
            )
            .order_by(
                ClientPayment.provider_status_checked_at.asc().nullsfirst(),
                ClientPayment.created_at.asc(),
            )
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        payment_ids = list(rows)
        if payment_ids:
            await session.execute(
                update(ClientPayment)
                .where(ClientPayment.id.in_(payment_ids))
                .values(provider_status_checked_at=now)
            )
            await session.commit()
        return payment_ids


async def get_lead_subscriptions(
    bot_id: int, lead_id: int | None = None, *, telegram_id: int | None = None,
) -> list[ClientPayment]:
    """Return recurring receipts with the actual Subscription state on the original."""
    from database.models import Subscription

    if (lead_id is None) == (telegram_id is None):
        raise ValueError("Provide exactly one subscription owner selector")
    # CRM resets archive leads and allow a fresh funnel entry. Paid history
    # still belongs to the same Telegram account in this bot.
    owned_leads = select(Lead.id).where(
        Lead.bot_id == bot_id,
        Lead.telegram_id == telegram_id,
    ) if telegram_id is not None else select(Lead.id).where(
        Lead.bot_id == bot_id,
        Lead.id == lead_id,
    )
    async with async_session() as session:
        rows = list(
            (
                await session.scalars(
                    select(ClientPayment)
                    .where(
                        ClientPayment.bot_id == bot_id,
                        ClientPayment.lead_id.in_(owned_leads),
                        ClientPayment.status == "succeeded",
                    )
                    .order_by(ClientPayment.created_at.desc())
                )
            ).all()
        )
        rows_state = (await session.execute(
            select(Subscription.initial_payment_id, Subscription.status, Subscription.tariff_snapshot, Subscription.tariff_id)
            .where(Subscription.bot_id == bot_id, Subscription.lead_id.in_(owned_leads))
            .order_by(Subscription.created_at.asc())
        )).all()
        states = {payment_id: (status, snapshot) for payment_id, status, snapshot, _ in rows_state}
        counts: dict[str, int] = {}
        for _, status, snapshot, tariff_id in rows_state:
            if tariff_id and status in ("active", "past_due") and (snapshot or {}).get("auto_renew", True) is True:
                counts[tariff_id] = counts.get(tariff_id, 0) + 1
    recurring = []
    for payment in rows:
        snapshot = payment.tariff_snapshot
        if not isinstance(snapshot, dict) or not {"recurring", "subscription"}.intersection(
            (snapshot.get("payment_type"), snapshot.get("paymentType"))
        ):
            continue
        if payment.id in states:
            status, state_snapshot = states[payment.id]
            enabled = status in ("active", "past_due") and (state_snapshot or {}).get("auto_renew", True) is True
            # Rows are detached. This is the display projection, not a DB write.
            payment.tariff_snapshot = {
                **snapshot,
                **({"subscription_terminated_at": True} if status == "terminated" else {}),
                "auto_renew": enabled,
                "registered_subscription": True,
                "registered_auto_renew": enabled,
                "recurring_identity_conflict": enabled and counts.get(payment.tariff_id, 0) > 1,
            }
        elif not snapshot.get("is_recurring_renewal") and counts.get(payment.tariff_id, 0):
            # A past receipt may not own today's agreement (the old implementation
            # could change its root). Keep the paid receipt without a fake cancel action.
            payment.tariff_snapshot = {
                **snapshot,
                "auto_renew": False,
                "recurring_paid_without_agreement": True,
            }
        recurring.append(payment)
    return recurring


async def get_messenger_subscription_payment_lead_id(
    payment_id: uuid.UUID | str, *, bot_id: int, telegram_id: int,
) -> int | None:
    """Resolve the original paid subscription owner, including archived leads."""
    try:
        normalized_id = uuid.UUID(str(payment_id))
    except (ValueError, TypeError):
        return None

    async with async_session() as session:
        row = (await session.execute(
            select(ClientPayment.lead_id, ClientPayment.tariff_snapshot)
            .join(Lead, Lead.id == ClientPayment.lead_id)
            .where(
                ClientPayment.id == normalized_id,
                ClientPayment.bot_id == bot_id,
                ClientPayment.status == "succeeded",
                Lead.bot_id == bot_id,
                Lead.telegram_id == telegram_id,
            )
        )).one_or_none()
    if row is None:
        return None
    lead_id, snapshot = row
    if (
        not isinstance(snapshot, dict)
        or not {"recurring", "subscription"}.intersection(
            (snapshot.get("payment_type"), snapshot.get("paymentType"))
        )
        or snapshot.get("is_recurring_renewal")
        or snapshot.get("subscription_terminated_at")
    ):
        return None
    return lead_id


async def get_unlinked_messenger_renewal(bot_id: int, telegram_id: int) -> ClientPayment | None:
    """Find a provably paid recent renewal that cannot expose management actions."""
    from database.models import PaymentAttempt, Subscription

    async with async_session() as session:
        renewed = (await session.scalars(
            select(ClientPayment)
            .join(Lead, Lead.id == ClientPayment.lead_id)
            .where(
                Lead.bot_id == bot_id,
                Lead.telegram_id == telegram_id,
                ClientPayment.bot_id == bot_id,
                ClientPayment.status == "succeeded",
                ClientPayment.idempotence_key.startswith("renewal-"),
            )
            .order_by(ClientPayment.created_at.desc())
            .limit(30)
        )).all()
        candidates = {}
        for payment in renewed:
            snapshot = payment.tariff_snapshot or {}
            if not snapshot.get("is_recurring_renewal") or snapshot.get("subscription_terminated_at"):
                continue
            try:
                attempt_id = uuid.UUID(payment.idempotence_key.removeprefix("renewal-"))
            except ValueError:
                continue
            candidates[attempt_id] = payment
        if not candidates:
            return None

        verified = (await session.execute(
            select(PaymentAttempt, Subscription)
            .join(Subscription, Subscription.id == PaymentAttempt.subscription_id)
            .where(
                PaymentAttempt.id.in_(candidates),
                PaymentAttempt.status == "succeeded",
                Subscription.bot_id == bot_id,
                Subscription.status != "terminated",
            )
            .order_by(PaymentAttempt.paid_at.desc())
        )).all()
        now = datetime.now(timezone.utc)
        for attempt, sub in verified:
            payment = candidates[attempt.id]
            if (
                sub.lead_id != payment.lead_id
                or sub.provider != payment.provider
                or attempt.provider != payment.provider
                or attempt.amount != payment.amount
                or attempt.currency != payment.currency
                or attempt.provider_payment_id != payment.provider_payment_id
            ):
                continue
            snapshot = payment.tariff_snapshot
            period = next((snapshot[key] for key in (
                "recurring_period", "recurringPeriod", "billing_period", "billingPeriod",
            ) if snapshot.get(key)), None)
            paid_at = attempt.paid_at
            if not paid_at or not period:
                continue
            if paid_at.tzinfo is None:
                paid_at = paid_at.replace(tzinfo=timezone.utc)
            if paid_at + compute_recurring_period_delta(period) <= now:
                continue

            initial = await session.get(ClientPayment, sub.initial_payment_id) if sub.initial_payment_id else None
            if initial is None:
                return payment
            if (initial.bot_id, initial.lead_id, initial.tariff_id) != (
                bot_id, payment.lead_id, payment.tariff_id,
            ):
                return payment
            old = initial.tariff_snapshot or {}
            if old.get("subscription_terminated_at"):
                continue
            if initial.status != "succeeded" or not {"recurring", "subscription"}.intersection(
                (old.get("payment_type"), old.get("paymentType"))
            ):
                return payment
    return None


async def cancel_client_payment_subscription(
    payment_id: uuid.UUID | str, lead_id: int, bot_id: int
) -> ClientPayment | None:
    """Disable auto_renew for a client's subscription payment."""
    try:
        normalized_id = uuid.UUID(str(payment_id))
    except (ValueError, TypeError):
        return None
    from sqlalchemy.orm.attributes import flag_modified

    async with async_session() as session:
        if not await lock_recurring_bot(session, bot_id):
            return None
        payment = await session.scalar(
            select(ClientPayment)
            .where(
                ClientPayment.id == normalized_id,
                ClientPayment.lead_id == lead_id,
                ClientPayment.bot_id == bot_id,
            )
            .with_for_update(of=ClientPayment)
        )
        if not payment:
            return None
        snapshot = dict(payment.tariff_snapshot or {})
        if (
            snapshot.get("payment_type") not in ("recurring", "subscription")
            and snapshot.get("paymentType") not in ("recurring", "subscription")
        ):
            return payment
        from database.models import Subscription

        sub = await session.scalar(
            select(Subscription)
            .where(
                Subscription.bot_id == bot_id,
                Subscription.lead_id == lead_id,
                Subscription.tariff_id == payment.tariff_id,
                Subscription.initial_payment_id == payment.id,
            )
            .order_by(Subscription.created_at.desc())
            .with_for_update(of=Subscription)
        )
        if sub is None and await has_identity_contract(
            session, bot_id=bot_id, lead_id=lead_id, tariff_id=payment.tariff_id,
        ):
            raise RecurringIdentityConflict(
                "Эта покупка не управляет действующим автосписанием. Откройте актуальную подписку в /sub."
            )
        snapshot["auto_renew"] = False
        snapshot["auto_renew_cancelled_at"] = datetime.now(timezone.utc).isoformat()
        payment.tariff_snapshot = snapshot
        flag_modified(payment, "tariff_snapshot")
        if sub and sub.status in ("active", "past_due", "failed"):
            sub_snapshot = dict(sub.tariff_snapshot or {})
            sub_snapshot["auto_renew"] = False
            sub_snapshot["auto_renew_cancelled_at"] = snapshot["auto_renew_cancelled_at"]
            sub.tariff_snapshot = sub_snapshot
            sub.status = "canceled"
            sub.canceled_at = datetime.now(timezone.utc)
            sub.last_error = "Отменено владельцем бота или клиентом"
            flag_modified(sub, "tariff_snapshot")

        await session.commit()
        await session.refresh(payment)
        return payment


class SubscriptionPaymentMethodRequired(ValueError):
    pass


async def resume_client_payment_subscription(
    payment_id: uuid.UUID | str, lead_id: int, bot_id: int, *, verified_method_id: str | None = None,
) -> ClientPayment | None:
    """Re-enable auto_renew for a client's subscription payment."""
    try:
        normalized_id = uuid.UUID(str(payment_id))
    except (ValueError, TypeError):
        return None
    from sqlalchemy.orm.attributes import flag_modified

    async with async_session() as session:
        if not await lock_recurring_bot(session, bot_id):
            return None
        payment = await session.scalar(
            select(ClientPayment)
            .where(
                ClientPayment.id == normalized_id,
                ClientPayment.lead_id == lead_id,
                ClientPayment.bot_id == bot_id,
            )
            .with_for_update(of=ClientPayment)
        )
        if not payment:
            return None
        snapshot = dict(payment.tariff_snapshot or {})
        if payment.status != "succeeded" or not {"recurring", "subscription"}.intersection(
            (snapshot.get("payment_type"), snapshot.get("paymentType"))
        ):
            raise ValueError("Возобновить можно только оплаченную подписку.")
        if snapshot.get("duplicate_recurring_registration"):
            raise RecurringIdentityConflict(
                "Этот заказ оплачен без второго автопродления. Управляйте текущей подпиской в /sub."
            )
        if snapshot.get("subscription_terminated_at") or snapshot.get("is_recurring_renewal") is True:
            raise ValueError("Подписка прекращена. Клиенту нужно оформить её заново.")
        from database.models import Subscription

        sub = await session.scalar(
            select(Subscription)
            .where(
                Subscription.bot_id == bot_id,
                Subscription.lead_id == lead_id,
                Subscription.tariff_id == payment.tariff_id,
                Subscription.initial_payment_id == payment.id,
            )
            .order_by(Subscription.created_at.desc())
            .limit(1)
            .with_for_update(of=Subscription)
        )
        if sub and sub.status == "terminated":
            raise ValueError("Подписка прекращена. Клиенту нужно оформить её заново.")
        if await has_identity_contract(
            session, bot_id=bot_id, lead_id=lead_id, tariff_id=payment.tariff_id,
            exclude_id=sub.id if sub else None,
        ):
            raise RecurringIdentityConflict(RECURRING_CONFLICT)
        if not sub and await session.scalar(
            select(Subscription.id).where(
                Subscription.bot_id == bot_id,
                Subscription.lead_id == lead_id,
                Subscription.tariff_id == payment.tariff_id,
            ).limit(1)
        ):
            raise ValueError("Откройте актуальную подписку клиента на этот тариф.")
        if (
            sub and sub.provider_payment_method_id and sub.status in ("active", "past_due")
            and (sub.tariff_snapshot or {}).get("auto_renew", True) is not False
        ):
            return payment
        if not sub or not sub.provider_payment_method_id:
            if not verified_method_id or payment.provider != "yookassa":
                raise SubscriptionPaymentMethodRequired(
                    "Нет сохранённого способа оплаты. Клиенту нужно оформить подписку заново."
                )
            if not sub:
                lead = await session.get(Lead, lead_id)
                period = (
                    snapshot.get("recurring_period") or snapshot.get("recurringPeriod")
                    or snapshot.get("billing_period") or snapshot.get("billingPeriod")
                )
                paid_at = payment.paid_at or payment.created_at
                sub = Subscription(
                    bot_id=bot_id, lead_id=lead_id, user_id=lead.telegram_id,
                    tariff_id=payment.tariff_id, initial_payment_id=payment.id,
                    provider=payment.provider, amount=payment.amount, currency=payment.currency,
                    tariff_snapshot=snapshot, last_charge_at=paid_at,
                    next_charge_at=paid_at + compute_recurring_period_delta(period),
                )
                session.add(sub)
            sub.provider_payment_method_id = verified_method_id
        snapshot["auto_renew"] = True
        snapshot.pop("auto_renew_cancelled_at", None)
        snapshot.pop("hidden_from_purchase_history_at", None)
        snapshot["auto_renew_resumed_at"] = datetime.now(timezone.utc).isoformat()
        payment.tariff_snapshot = snapshot
        flag_modified(payment, "tariff_snapshot")
        if sub:
            sub_snapshot = dict(sub.tariff_snapshot or {})
            sub_snapshot["auto_renew"] = True
            sub_snapshot.pop("auto_renew_cancelled_at", None)
            sub_snapshot["auto_renew_resumed_at"] = snapshot["auto_renew_resumed_at"]
            sub.tariff_snapshot = sub_snapshot
            sub.status = "active"
            sub.canceled_at = None
            sub.retry_count = 0
            sub.failed_at = None
            sub.last_error = None
            if not sub.next_charge_at or sub.next_charge_at <= datetime.now(timezone.utc):
                sub.next_charge_at = datetime.now(timezone.utc) + compute_recurring_period_delta(
                    sub_snapshot.get("recurring_period")
                    or sub_snapshot.get("recurringPeriod")
                    or sub_snapshot.get("billing_period")
                    or sub_snapshot.get("billingPeriod")
                )
            flag_modified(sub, "tariff_snapshot")

        await session.commit()
        await session.refresh(payment)
        return payment

