"""Recurring contracts are scoped to a bot's messenger identity, not its CRM lead row."""

from sqlalchemy import String, and_, cast, or_, select
from sqlalchemy.orm import aliased

from database.models import BotConfig, Lead, PaymentAttempt, Subscription, async_session


class RecurringIdentityConflict(ValueError):
    """Starting or charging this recurring contract could charge the same tariff twice."""


RECURRING_CONFLICT = (
    "Для этого тарифа уже есть автопродление или незавершённое списание. "
    "Не оплачивайте повторно. Откройте /sub или обратитесь к владельцу бота."
)
RECURRING_HOLD = (
    "Обнаружено несколько автопродлений этого тарифа. "
    "Списания приостановлены, пока не останется одна подписка. Оплаченный доступ не меняется."
)


async def lock_recurring_bot(session, bot_id: int) -> bool:
    # CRM can contain several rows for one messenger user. A short bot-row lock
    # serializes registration, resumption and charge claims without locking the network call.
    # PostgreSQL NO KEY UPDATE does not block foreign-key checks on new ledger rows.
    row = await session.scalar(
        select(BotConfig.id).where(BotConfig.id == bot_id)
        .with_for_update(of=BotConfig, key_share=True)
    )
    return row is not None


def live_charge_contract(sub):
    # Include all unresolved attempts, even for a contract canceled in the meantime.
    # JSON strings are treated conservatively; the claim still requires a real True.
    auto = cast(sub.tariff_snapshot["auto_renew"].as_string(), String)
    return or_(
        and_(sub.status.in_(("active", "past_due")), or_(auto.is_(None), auto.in_(("true", "1")))),
        select(PaymentAttempt.id).where(
            PaymentAttempt.subscription_id == sub.id,
            PaymentAttempt.status == "pending",
        ).correlate(sub).exists(),
    )


async def has_identity_contract(session, *, bot_id: int, lead_id: int, tariff_id: str | None,
                                exclude_id=None) -> bool:
    if not tariff_id or not tariff_id.strip():
        return False
    actor = aliased(Lead)
    messenger_id = select(actor.telegram_id).where(
        actor.id == lead_id, actor.bot_id == bot_id
    ).scalar_subquery()
    candidates = select(Subscription.id).join(
        Lead, and_(Lead.id == Subscription.lead_id, Lead.bot_id == Subscription.bot_id)
    ).where(
        Subscription.bot_id == bot_id,
        Subscription.tariff_id == tariff_id,
        Lead.telegram_id == messenger_id,
        live_charge_contract(Subscription),
    )
    if exclude_id is not None:
        candidates = candidates.where(Subscription.id != exclude_id)
    return await session.scalar(candidates.limit(1)) is not None


def different_identity_contract(current_lead):
    other, other_lead = aliased(Subscription), aliased(Lead)
    return select(other.id).join(
        other_lead, and_(other_lead.id == other.lead_id, other_lead.bot_id == other.bot_id)
    ).where(
        other.id != Subscription.id,
        other.bot_id == Subscription.bot_id,
        other.tariff_id == Subscription.tariff_id,
        Subscription.tariff_id != "",
        other_lead.telegram_id == current_lead.telegram_id,
        live_charge_contract(other),
    ).correlate(Subscription, current_lead).exists()


async def ensure_recurring_purchase_available(payment) -> None:
    # This is a preflight before contacting a provider, not the authoritative
    # write guard. The verified callback independently enforces the invariant.
    snapshot = payment.tariff_snapshot or {}
    if (
        payment.status != "pending" or payment.amount <= 0
        or not {"recurring", "subscription"}.intersection(
            (snapshot.get("payment_type"), snapshot.get("paymentType"))
        )
    ):
        return
    async with async_session() as session:
        if await has_identity_contract(
            session, bot_id=payment.bot_id, lead_id=payment.lead_id, tariff_id=payment.tariff_id,
        ):
            raise RecurringIdentityConflict(RECURRING_CONFLICT)
