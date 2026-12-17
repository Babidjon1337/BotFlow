"""Persistence for paid access to private Telegram channels and groups."""

import re
import uuid
from datetime import datetime, timezone, timedelta

from sqlalchemy import and_, or_, select

from database.models import ChatAccessGrant, ClientPayment, Lead, async_session


def compute_recurring_period_delta(period: str | None) -> timedelta:
    """Return timedelta for recurring tariff period (default 30 days)."""
    if not period:
        return timedelta(days=30)
    p = str(period).lower().strip()
    if p in ("1_week", "week", "1 week", "7_days", "7 days", "7d", "1 нед", "1 неделя"):
        return timedelta(days=7)
    elif p in ("3_months", "3months", "3 months", "90_days", "90 days", "90d", "3 мес", "3 месяца"):
        return timedelta(days=90)
    elif p in ("1_year", "year", "1 year", "365_days", "365 days", "365d", "1 год", "год"):
        return timedelta(days=365)
    elif p in ("1_month", "month", "1 month", "30_days", "30 days", "30d", "1 мес", "1 месяц"):
        return timedelta(days=30)

    # Check for custom intervals
    nums = re.findall(r"\d+", p)
    val = int(nums[0]) if nums else 1

    if any(k in p for k in ("day", "дн", "ден", "d")):
        return timedelta(days=val)
    elif any(k in p for k in ("week", "нед", "w")):
        return timedelta(days=val * 7)
    elif any(k in p for k in ("month", "мес", "m")):
        return timedelta(days=val * 30)
    elif any(k in p for k in ("year", "год", "лет", "y")):
        return timedelta(days=val * 365)

    return timedelta(days=30)


async def has_other_paid_chat_access(session, grant, *, messenger_id: int, now: datetime) -> bool:
    # Issued can mean a new paid period for someone who already joined via an older
    # invitation. It protects existing membership, not proof of new admission.
    other = await session.scalar(
        select(ChatAccessGrant.id)
        .join(Lead, and_(Lead.id == ChatAccessGrant.lead_id, Lead.bot_id == ChatAccessGrant.bot_id))
        .join(ClientPayment, and_(
            ClientPayment.id == ChatAccessGrant.client_payment_id,
            ClientPayment.bot_id == ChatAccessGrant.bot_id,
            ClientPayment.lead_id == ChatAccessGrant.lead_id,
        ))
        .where(
            ChatAccessGrant.id != grant.id,
            ChatAccessGrant.bot_id == grant.bot_id,
            ChatAccessGrant.chat_id == grant.chat_id,
            Lead.telegram_id == messenger_id,
            ClientPayment.status == "succeeded",
            ChatAccessGrant.status.in_(("active", "issued")),
            or_(ChatAccessGrant.expires_at.is_(None), ChatAccessGrant.expires_at > now),
        ).limit(1)
    )
    return other is not None


async def get_chat_access_grant_for_payment(payment_id: uuid.UUID) -> ChatAccessGrant | None:
    async with async_session() as session:
        return await session.scalar(
            select(ChatAccessGrant).where(ChatAccessGrant.client_payment_id == payment_id)
        )


async def get_chat_access_grants_for_payment(payment_id: uuid.UUID) -> list[ChatAccessGrant]:
    async with async_session() as session:
        return list(
            (
                await session.scalars(
                    select(ChatAccessGrant).where(ChatAccessGrant.client_payment_id == payment_id)
                )
            ).all()
        )


async def create_chat_access_grant(
    *,
    bot_id: int,
    lead_id: int,
    payment_id: uuid.UUID,
    chat_id: str,
    invite_link: str,
    access_mode: str,
    expires_at: datetime | None,
) -> ChatAccessGrant:
    async with async_session() as session:
        grant = ChatAccessGrant(
            bot_id=bot_id,
            lead_id=lead_id,
            client_payment_id=payment_id,
            chat_id=chat_id,
            invite_link=invite_link,
            access_mode=access_mode,
            expires_at=expires_at,
        )
        session.add(grant)
        await session.commit()
        await session.refresh(grant)
        return grant


async def activate_chat_access_grant(
    *, bot_id: int, lead_telegram_id: int, chat_id: str, invite_link: str
) -> ChatAccessGrant | None:
    async with async_session() as session:
        grant = await session.scalar(
            select(ChatAccessGrant)
            .where(
                ChatAccessGrant.bot_id == bot_id,
                ChatAccessGrant.chat_id == str(chat_id),
                ChatAccessGrant.invite_link == invite_link,
            )
        )
        if not grant or grant.status != "issued" or (grant.expires_at and grant.expires_at <= datetime.now(timezone.utc)):
            return None
        # The invite URL alone is not sufficient: it must be used by the buyer.
        from database.models import Lead

        lead = await session.get(Lead, grant.lead_id)
        if not lead or lead.telegram_id != lead_telegram_id:
            return None
        grant.status = "active"
        grant.joined_at = datetime.now(timezone.utc)
        await session.commit()
        await session.refresh(grant)
        return grant


async def process_paid_chat_join_request(*, bot_id, chat_id, invite_link, user_id, approve):
    """Treat unrelated manual invite links as owned by the community, not BotFlow."""
    from database.models import ClientPayment, Lead

    async with async_session() as session:
        candidate = await session.scalar(select(ChatAccessGrant).where(
            ChatAccessGrant.bot_id == bot_id,
            ChatAccessGrant.chat_id == str(chat_id),
            ChatAccessGrant.invite_link == invite_link,
        ))
        if not candidate:
            return False, None
        payment = await session.get(ClientPayment, candidate.client_payment_id, with_for_update=True)
        lead = await session.get(Lead, candidate.lead_id, with_for_update=True)
        grant = await session.get(ChatAccessGrant, candidate.id, populate_existing=True, with_for_update=True)
        if (
            not grant or not lead or lead.bot_id != bot_id or lead.telegram_id != user_id
            or not payment or payment.bot_id != bot_id or payment.lead_id != lead.id
            or payment.status != "succeeded"
            or (payment.tariff_snapshot or {}).get("subscription_terminated_at")
            or grant.status != "issued"
            or (grant.expires_at and grant.expires_at <= datetime.now(timezone.utc))
        ):
            return True, None
        await approve()
        grant.status = "active"
        grant.joined_at = datetime.now(timezone.utc)
        await session.commit()
        return True, grant


async def get_expired_chat_access_grants(limit: int = 100) -> list[ChatAccessGrant]:
    """Return all active grants whose expires_at is past now."""
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        return list(
            (
                await session.scalars(
                    select(ChatAccessGrant)
                    .where(
                        or_(
                            and_(ChatAccessGrant.status.in_(("active", "issued")), ChatAccessGrant.expires_at <= now),
                            ChatAccessGrant.status == "revoking",
                        ),
                    )
                    .limit(limit)
                )
            ).all()
        )


async def mark_chat_access_grant_revoked(grant_id: uuid.UUID | str) -> None:
    """Mark a grant as revoked."""
    try:
        normalized_id = uuid.UUID(str(grant_id))
    except (ValueError, TypeError):
        return
    async with async_session() as session:
        grant = await session.get(ChatAccessGrant, normalized_id)
        if grant:
            grant.status = "revoked"
            await session.commit()


async def extend_chat_access_grants_for_payment(
    payment_id: uuid.UUID | str,
    period_delta: timedelta | None = None,
) -> list[ChatAccessGrant]:
    """Extend expires_at for all grants belonging to this client payment upon renewal."""
    try:
        normalized_id = uuid.UUID(str(payment_id))
    except (ValueError, TypeError):
        return []
    now = datetime.now(timezone.utc)
    from database.models import ClientPayment
    from sqlalchemy.orm.attributes import flag_modified

    async with async_session() as session:
        payment = await session.get(ClientPayment, normalized_id, with_for_update=True)
        if not payment or (payment.tariff_snapshot or {}).get("subscription_terminated_at"):
            return []

        if period_delta is None:
            snapshot = payment.tariff_snapshot or {}
            period = (
                snapshot.get("recurring_period")
                or snapshot.get("recurringPeriod")
                or snapshot.get("billing_period")
                or snapshot.get("billingPeriod")
            )
            period_delta = compute_recurring_period_delta(period)

        grants = list(
            (
                await session.scalars(
                    select(ChatAccessGrant).where(ChatAccessGrant.client_payment_id == normalized_id, ChatAccessGrant.status.in_(("active", "issued", "expired")))
                )
            ).all()
        )

        for grant in grants:
            base_time = grant.expires_at if (grant.expires_at and grant.expires_at > now) else now
            grant.expires_at = base_time + period_delta
            if grant.status == "expired":
                grant.status = "issued"

        if isinstance(payment.tariff_snapshot, dict):
            snapshot = dict(payment.tariff_snapshot)
            snapshot.setdefault("auto_renew", True)
            payment.tariff_snapshot = snapshot
            flag_modified(payment, "tariff_snapshot")

        await session.commit()
        for g in grants:
            await session.refresh(g)
        return grants


async def revoke_chat_access_grants_for_payment(
    payment_id: uuid.UUID | str,
) -> list[ChatAccessGrant]:
    """Revoke all grants belonging to this client payment."""
    try:
        normalized_id = uuid.UUID(str(payment_id))
    except (ValueError, TypeError):
        return []
    async with async_session() as session:
        grants = list(
            (
                await session.scalars(
                    select(ChatAccessGrant).where(ChatAccessGrant.client_payment_id == normalized_id)
                )
            ).all()
        )
        for g in grants:
            g.status = "revoked"
        await session.commit()
        for g in grants:
            await session.refresh(g)
        return grants
