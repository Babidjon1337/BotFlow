"""Paid MAX group membership. Serialize changes per customer across workers."""

from datetime import datetime, timezone

from sqlalchemy import or_, select

from database.models import ChatAccessGrant, ClientPayment, Lead, async_session
from database.requests.chat_access_rq import compute_recurring_period_delta
from database.requests.connected_chat_rq import list_connected_chats
from database.requests.max_bot_rq import get_max_bot_connection
from services.max_api import MaxAPI
from services.security import crypto


async def max_client(bot_id):
    connection = await get_max_bot_connection(bot_id)
    if not connection:
        raise ValueError("Подключите бота MAX.")
    return MaxAPI(crypto.decrypt(connection.token_enc))


async def verify_groups(bot_config, chat_ids, http_session=None):
    if not chat_ids:
        return
    connected = {c.chat_id for c in await list_connected_chats(bot_config.id)}
    api = await max_client(bot_config.id)
    for chat_id in chat_ids:
        if str(chat_id) not in connected:
            raise ValueError("Подключите группу MAX к этому боту.")
        try:
            chat = await api.get_chat(int(chat_id))
            member = await api.get_membership(int(chat_id))
        except Exception as exc:
            raise ValueError("MAX не подтвердил права бота в группе.") from exc
        if chat.get("type") != "chat" or chat.get("is_public") is not False:
            raise ValueError("Выберите закрытую группу MAX.")
        if not member.get("is_admin") or "add_remove_members" not in (member.get("permissions") or []):
            raise ValueError("Дайте боту MAX право добавлять и удалять участников.")


def delivery_items(snapshot):
    items = snapshot.get("deliverables") or []
    if items:
        return items
    kind = snapshot.get("actionType") or snapshot.get("action_type")
    data = snapshot.get("actionData") or snapshot.get("action_data")
    if kind == "group" and data:
        from services.chat_access import _parse_chat_ids
        return [{"type": "group", "chatId": cid} for cid in _parse_chat_ids(str(data))]
    if data and kind in ("text", "link"):
        return [{"type": kind, "content": data, "url": data}]
    return []


def access_end(payment):
    snapshot = payment.tariff_snapshot
    if (snapshot.get("payment_type") or snapshot.get("paymentType")) not in ("subscription", "recurring"):
        return None
    period = (snapshot.get("recurringPeriod") or snapshot.get("recurring_period")
              or snapshot.get("billingPeriod") or snapshot.get("billing_period"))
    return (payment.paid_at or payment.created_at) + compute_recurring_period_delta(period)


async def _lock_lead(session, bot_id, lead_id):
    lead = await session.scalar(select(Lead).where(
        Lead.id == lead_id, Lead.bot_id == bot_id
    ).with_for_update())
    if not lead:
        raise ValueError("Участник MAX не найден.")
    return lead


async def _grant_group(api, payment, chat_id):
    async with async_session() as session:
        order = await session.get(ClientPayment, payment.id, with_for_update=True)
        if not order or order.status != "succeeded" or order.tariff_snapshot.get("subscription_terminated_at"):
            raise ValueError("Оплата недействительна.")
        lead = await _lock_lead(session, order.bot_id, order.lead_id)
        now = datetime.now(timezone.utc)
        end = access_end(order)
        if end and end <= now:
            raise ValueError("Срок доступа закончился.")
        grant = await session.scalar(select(ChatAccessGrant).where(
            ChatAccessGrant.client_payment_id == order.id, ChatAccessGrant.chat_id == chat_id
        ).with_for_update())
        if grant and grant.status in ("revoked", "revoking"):
            raise ValueError("Доступ отозван.")
        if not grant:
            grant = ChatAccessGrant(
                bot_id=order.bot_id, lead_id=lead.id, chat_id=chat_id,
                client_payment_id=order.id, invite_link=f"max:{order.id}:{chat_id}",
                access_mode="member", status="issued", expires_at=end,
            )
            session.add(grant)
            await session.flush()
        if not await api.is_member(int(chat_id), lead.telegram_id):
            await api.add_member(int(chat_id), lead.telegram_id)
            if not await api.is_member(int(chat_id), lead.telegram_id):
                raise ValueError("MAX пока не подтвердил вступление в группу.")
        grant.status = "active"
        grant.joined_at = grant.joined_at or now
        await session.commit()


async def deliver_max_payment(payment):
    items = delivery_items(payment.tariff_snapshot)
    groups = {str(d.get("chatId") or d.get("chat_id")) for d in items if d.get("type") == "group"}
    if any(d.get("type") not in ("group", "link", "text") for d in items):
        raise ValueError("Тип выдачи не поддерживается в MAX.")
    api = await max_client(payment.bot_id)
    renewed = payment.tariff_snapshot.get("is_recurring_renewal")
    lines = ["Подписка продлена." if renewed else "Оплата подтверждена.",
             str(payment.tariff_snapshot.get("name") or "Тариф")]
    if groups:
        await verify_groups(payment.bot, groups)
        for chat_id in sorted(groups):
            await _grant_group(api, payment, chat_id)
        lines.append("Доступ к группам MAX подтверждён.")
    for item in items:
        if item.get("type") in ("text", "link"):
            lines.append(str(item.get("content") or item.get("url") or ""))
    await api.send_message(payment.lead.telegram_id, "\n".join(lines))


async def revoke_max_grant(grant):
    api = await max_client(grant.bot_id)
    async with async_session() as session:
        lead = await _lock_lead(session, grant.bot_id, grant.lead_id)
        current = await session.get(ChatAccessGrant, grant.id, with_for_update=True)
        now = datetime.now(timezone.utc)
        if not current or current.status in {"revoked", "expired"}:
            return False
        if current.status != "revoking" and (not current.expires_at or current.expires_at > now):
            return False
        protected = await session.scalar(select(ChatAccessGrant.id).where(
            ChatAccessGrant.bot_id == current.bot_id, ChatAccessGrant.lead_id == lead.id,
            ChatAccessGrant.chat_id == current.chat_id, ChatAccessGrant.id != current.id,
            ChatAccessGrant.status.in_(("active", "issued")),
            or_(ChatAccessGrant.expires_at.is_(None), ChatAccessGrant.expires_at > now),
        ).limit(1))
        removed = False
        chat = int(current.chat_id)
        if not protected and await api.is_member(chat, lead.telegram_id):
            await api.remove_member(chat, lead.telegram_id)
            if await api.is_member(chat, lead.telegram_id):
                raise ValueError("MAX пока не подтвердил удаление участника.")
            removed = True
        current.status = "revoked" if current.status == "revoking" else "expired"
        await session.commit()
        return removed


async def revoke_max_grants(grants):
    removed = pending = 0
    for grant in grants:
        try:
            removed += int(await revoke_max_grant(grant))
        except Exception:
            pending += 1
    return removed, pending
