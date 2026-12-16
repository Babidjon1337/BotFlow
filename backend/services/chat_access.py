"""Safe paid access to private Telegram channels and supergroups."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from html import escape
from typing import List

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.types import ChatPermissions

from database.requests.chat_access_rq import (
    create_chat_access_grant,
    get_chat_access_grant_for_payment,
    get_chat_access_grants_for_payment,
)
from loggers import logger
from services.security import crypto


class ChatAccessError(Exception):
    pass


def _normalise_chat_id(value: str) -> str:
    chat_id = value.strip()
    if not chat_id:
        raise ChatAccessError("Выберите подключённый канал или группу.")
    return chat_id


async def verify_chat_delivery(bot_config, chat_id: str, access_mode: str, http_session):
    """Verify that a client bot can create the configured paid access."""
    chat_id = _normalise_chat_id(chat_id)
    token = crypto.decrypt(bot_config.bot_token_enc)
    bot = Bot(token=token, session=http_session, default=DefaultBotProperties(parse_mode="HTML"))
    try:
        chat = await bot.get_chat(chat_id)
        member = await bot.get_chat_member(chat.id, bot.id)
    except Exception as exc:
        logger.warning(
            "Не удалось проверить чат для выдачи доступа: bot_id=%s, chat_id=%s, error=%s",
            bot_config.id,
            chat_id,
            exc,
        )
        raise ChatAccessError(
            "Бот не может проверить этот чат. Убедитесь, что выбран именно чат из списка и бот добавлен в него администратором."
        ) from exc

    if getattr(member, "status", "") not in {"administrator", "creator"}:
        logger.warning(
            "У бота нет статуса администратора: bot_id=%s, chat_id=%s, status=%s",
            bot_config.id,
            chat.id,
            getattr(member, "status", None),
        )
        raise ChatAccessError("Бот должен быть администратором закрытого чата.")
    if not getattr(member, "can_invite_users", False):
        logger.warning(
            "У бота нет права приглашать пользователей: bot_id=%s, chat_id=%s",
            bot_config.id,
            chat.id,
        )
        raise ChatAccessError("Дайте боту право создавать пригласительные ссылки.")
    if chat.type not in {"channel", "supergroup", "group"} or getattr(chat, "username", None) or getattr(chat, "active_usernames", None):
        raise ChatAccessError("Для платного доступа выберите закрытый канал или группу.")
    if not getattr(member, "can_restrict_members", False):
        raise ChatAccessError("Дайте боту право ограничивать и удалять участников.")
    if access_mode == "read_only":
        if chat.type != "supergroup":
            raise ChatAccessError("Режим «Только чтение» доступен только для супергруппы.")
        if not getattr(member, "can_restrict_members", False):
            raise ChatAccessError("Для режима «Только чтение» дайте боту право ограничивать участников.")
    return chat


def _parse_chat_ids(action_data: str) -> List[str]:
    """Parse actionData which may be a single chat_id or a JSON array of chat_ids."""
    value = (action_data or "").strip()
    if not value:
        raise ChatAccessError("Выберите канал или группу для выдачи доступа.")
    if value.startswith("["):
        try:
            ids = json.loads(value)
            if isinstance(ids, list) and ids:
                return [str(i).strip() for i in ids if str(i).strip()]
        except json.JSONDecodeError:
            pass
    return [value]


async def issue_paid_chat_invites_map(
    *, bot_config, payment, tariff: dict, http_session
) -> dict[str, str]:
    """Issue or retrieve unique invite links per chat ID for a payment.

    Returns a dict mapping str(chat_id) -> invite_link.
    """
    existing = await get_chat_access_grants_for_payment(payment.id)
    existing_chat_ids = {str(g.chat_id) for g in existing}
    chat_links: dict[str, str] = {
        str(g.chat_id): g.invite_link for g in existing if g.status in ("issued", "active")
    }

    deliverables = tariff.get("deliverables")
    if not deliverables and payment and getattr(payment, "tariff_id", None):
        try:
            from database.requests.tariff_rq import get_tariff_by_id
            db_t = await get_tariff_by_id(payment.tariff_id)
            if db_t and getattr(db_t, "deliverables", None):
                deliverables = db_t.deliverables
        except Exception:
            pass
    chat_ids: List[str] = []
    if deliverables and isinstance(deliverables, list):
        for d in deliverables:
            if isinstance(d, dict) and d.get("type") in ("channel", "group"):
                cid = d.get("chatId") or d.get("chat_id")
                if cid and str(cid).strip() not in chat_ids:
                    chat_ids.append(str(cid).strip())
    if not chat_ids:
        raw_data = str(tariff.get("actionData") or tariff.get("action_data") or "")
        chat_ids = _parse_chat_ids(raw_data)

    pending_chat_ids = [cid for cid in chat_ids if cid not in existing_chat_ids]
    if not pending_chat_ids:
        return chat_links

    raw_access_mode = tariff.get("chatAccessMode") or tariff.get("chat_access_mode") or "member"
    token = crypto.decrypt(bot_config.bot_token_enc)
    bot = Bot(token=token, session=http_session, default=DefaultBotProperties(parse_mode="HTML"))

    errors: List[str] = []
    for chat_id in pending_chat_ids:
        chat_access_mode = "member"
        if isinstance(raw_access_mode, str) and raw_access_mode.startswith("{"):
            try:
                modes = json.loads(raw_access_mode)
                chat_access_mode = modes.get(chat_id, "member")
            except Exception:
                chat_access_mode = "member"
        elif isinstance(raw_access_mode, dict):
            chat_access_mode = raw_access_mode.get(chat_id, "member")
        else:
            chat_access_mode = str(raw_access_mode)

        try:
            chat = await verify_chat_delivery(bot_config, chat_id, chat_access_mode, http_session)
            link_title = f"Доступ {str(payment.id)[:8]}" if getattr(payment, "provider", "") == "free" else f"Оплата {str(payment.id)[:8]}"
            is_recurring = (
                tariff.get("payment_type") == "recurring"
                or tariff.get("paymentType") == "recurring"
                or (
                    bool(payment.tariff_snapshot)
                    and (
                        payment.tariff_snapshot.get("payment_type") == "recurring"
                        or payment.tariff_snapshot.get("paymentType") == "recurring"
                    )
                )
            )
            expires_at = None
            if is_recurring:
                from database.requests.chat_access_rq import compute_recurring_period_delta
                period = (
                    tariff.get("recurring_period")
                    or tariff.get("recurringPeriod")
                    or tariff.get("billing_period")
                    or tariff.get("billingPeriod")
                    or (
                        payment.tariff_snapshot.get("recurring_period")
                        if payment.tariff_snapshot
                        else None
                    )
                    or (
                        payment.tariff_snapshot.get("recurringPeriod")
                        if payment.tariff_snapshot
                        else None
                    )
                    or (
                        payment.tariff_snapshot.get("billing_period")
                        if payment.tariff_snapshot
                        else None
                    )
                    or (
                        payment.tariff_snapshot.get("billingPeriod")
                        if payment.tariff_snapshot
                        else None
                    )
                )
                base_time = payment.paid_at or datetime.now(timezone.utc)
                expires_at = base_time + compute_recurring_period_delta(period)

            now = datetime.now(timezone.utc)
            if expires_at and expires_at <= now:
                raise ChatAccessError("Оплаченный период закончился.")
            link_expiry = min(now + timedelta(minutes=30), expires_at) if expires_at else now + timedelta(minutes=30)
            invite = await bot.create_chat_invite_link(
                chat_id=chat.id, name=link_title, expire_date=link_expiry, creates_join_request=True,
            )
            await create_chat_access_grant(
                bot_id=bot_config.id,
                lead_id=payment.lead_id,
                payment_id=payment.id,
                chat_id=str(chat.id),
                invite_link=invite.invite_link,
                access_mode=chat_access_mode,
                expires_at=expires_at,
            )
            chat_links[str(chat.id)] = invite.invite_link
            chat_links[str(chat_id)] = invite.invite_link
            logger.info(
                "Создан персональный инвайт: bot_id=%s, payment_id=%s, chat_id=%s",
                bot_config.id, payment.id, chat.id,
            )
        except Exception as exc:
            logger.error("Ошибка при создании инвайта в чат %s: %s", chat_id, exc)
            errors.append(f"Чат {chat_id}: {exc}")

    if not chat_links and errors:
        raise ChatAccessError("; ".join(errors))

    return chat_links


async def issue_paid_chat_invites(
    *, bot_config, payment, tariff: dict, http_session
) -> List[str]:
    """Create invite links (one per selected chat) after a verified payment.

    Idempotent: if grants already exist for this payment, returns the cached links.
    Supports both legacy single-chat and new multi-chat (JSON array) actionData.
    """
    links_map = await issue_paid_chat_invites_map(
        bot_config=bot_config, payment=payment, tariff=tariff, http_session=http_session
    )
    deliverables = tariff.get("deliverables")
    chat_ids: List[str] = []
    if deliverables and isinstance(deliverables, list):
        for d in deliverables:
            if isinstance(d, dict) and d.get("type") in ("channel", "group"):
                cid = d.get("chatId") or d.get("chat_id")
                if cid and str(cid).strip() not in chat_ids:
                    chat_ids.append(str(cid).strip())
    if not chat_ids:
        raw_data = str(tariff.get("actionData") or tariff.get("action_data") or "")
        chat_ids = _parse_chat_ids(raw_data)

    result = []
    for cid in chat_ids:
        if cid in links_map:
            result.append(links_map[cid])
    if not result and links_map:
        result = list(dict.fromkeys(links_map.values()))
    return result


async def issue_paid_chat_invite(
    *, bot_config, payment, tariff: dict, http_session
) -> str:
    """Backward-compatible wrapper — returns the first invite link."""
    links = await issue_paid_chat_invites(
        bot_config=bot_config, payment=payment, tariff=tariff, http_session=http_session
    )
    return links[0] if links else ""


async def apply_joined_member_access(*, bot, grant, user_id: int) -> None:
    """Apply the only safe per-member profile currently supported by Telegram."""
    if grant.access_mode != "read_only":
        return
    try:
        await bot.restrict_chat_member(
            chat_id=grant.chat_id,
            user_id=user_id,
            permissions=ChatPermissions(
                can_send_messages=False,
                can_send_audios=False,
                can_send_documents=False,
                can_send_photos=False,
                can_send_videos=False,
                can_send_video_notes=False,
                can_send_voice_notes=False,
                can_send_polls=False,
                can_send_other_messages=False,
                can_add_web_page_previews=False,
                can_change_info=False,
                can_invite_users=False,
                can_pin_messages=False,
            ),
            use_independent_chat_permissions=True,
        )
    except Exception as exc:
        logger.warning("Не удалось применить профиль доступа к чату %s: %s", grant.chat_id, exc)


def _is_chat_member(member) -> bool:
    status = getattr(member, "status", None)
    if status == "restricted":
        return bool(getattr(member, "is_member", False))
    if status in {"member", "administrator", "creator"}:
        return True
    if status in {"left", "kicked"}:
        return False
    raise ChatAccessError("Telegram не подтвердил статус участника.")



def _invite_already_removed(exc) -> bool:
    message = str(exc).casefold()
    return any(marker in message for marker in (
        "invite_hash_expired", "invite_hash_revoked", "invite link is revoked",
        "invite link has expired", "invite link was revoked",
    ))


async def refresh_telegram_subscription_invites(bot, *, bot_id: int, user_id: int, payment_id) -> list[str]:
    """Reissue only unexpired grants owned by this buyer, never another chat or invoice."""
    from aiogram.exceptions import TelegramBadRequest
    from sqlalchemy import select
    from database.models import ChatAccessGrant, ClientPayment, Lead, async_session

    async with async_session() as session:
        payment = await session.get(ClientPayment, payment_id, with_for_update=True)
        if (
            not payment or payment.bot_id != bot_id or payment.status != "succeeded"
            or (payment.tariff_snapshot or {}).get("subscription_terminated_at")
        ):
            return []
        lead = await session.get(Lead, payment.lead_id, with_for_update=True)
        if not lead or lead.bot_id != bot_id or lead.telegram_id != user_id:
            return []
        grants = (await session.scalars(select(ChatAccessGrant).where(
            ChatAccessGrant.client_payment_id == payment.id,
            ChatAccessGrant.bot_id == bot_id,
            ChatAccessGrant.lead_id == lead.id,
            ChatAccessGrant.status.in_(("active", "issued")),
        ).order_by(ChatAccessGrant.id).with_for_update())).all()
        links = []
        snapshot = payment.tariff_snapshot or {}
        recurring = (snapshot.get("payment_type") or snapshot.get("paymentType")) in ("recurring", "subscription")
        for grant in grants:
            now = datetime.now(timezone.utc)
            if (
                grant.invite_link.startswith("max:")
                or (grant.expires_at is not None and grant.expires_at <= now)
                or (recurring and grant.expires_at is None)
            ):
                continue
            invite_expiry = now + timedelta(minutes=30)
            if grant.expires_at:
                invite_expiry = min(invite_expiry, grant.expires_at)
            chat_id = int(grant.chat_id)
            if _is_chat_member(await bot.get_chat_member(chat_id=chat_id, user_id=user_id)):
                continue
            try:
                if not await bot.revoke_chat_invite_link(chat_id=chat_id, invite_link=grant.invite_link):
                    raise ChatAccessError("Не удалось отозвать старую ссылку Telegram.")
            except TelegramBadRequest as exc:
                if not _invite_already_removed(exc):
                    raise
            next_link = await bot.create_chat_invite_link(
                chat_id=chat_id, name=f"Доступ {str(payment.id)[:8]}", creates_join_request=True,
                expire_date=invite_expiry,
            )
            grant.invite_link = next_link.invite_link
            grant.status = "issued"
            grant.joined_at = None
            # One chat can be refreshed even if Telegram denies another chat.
            await session.flush()
            links.append(next_link.invite_link)
        if links:
            await session.commit()
        return links


async def expire_telegram_chat_grant(bot, candidate) -> int | None:
    """Re-check expiration/overlapping access and only record completed revocation."""
    from aiogram.exceptions import TelegramBadRequest
    from sqlalchemy import or_, select
    from database.models import ChatAccessGrant, ClientPayment, Lead, async_session

    async with async_session() as session:
        # Keep the same lock order as confirmation/renewal and paid admission.
        await session.get(ClientPayment, candidate.client_payment_id, with_for_update=True)
        lead = await session.get(Lead, candidate.lead_id, with_for_update=True)
        grant = await session.get(ChatAccessGrant, candidate.id, with_for_update=True)
        now = datetime.now(timezone.utc)
        if not grant or grant.status not in {"active", "issued", "revoking"}:
            return None
        if grant.status != "revoking" and (not grant.expires_at or grant.expires_at > now):
            return None
        if not lead:
            raise ChatAccessError("Покупатель для отзыва доступа не найден.")
        protected = await session.scalar(select(ChatAccessGrant.id).where(
            ChatAccessGrant.id != grant.id,
            ChatAccessGrant.bot_id == grant.bot_id,
            ChatAccessGrant.lead_id == grant.lead_id,
            ChatAccessGrant.chat_id == grant.chat_id,
            ChatAccessGrant.status == "active",
            or_(ChatAccessGrant.expires_at.is_(None), ChatAccessGrant.expires_at > now),
        ).limit(1))
        chat_id = int(grant.chat_id)
        invite_error = None
        try:
            if not await bot.revoke_chat_invite_link(chat_id=chat_id, invite_link=grant.invite_link):
                raise ChatAccessError("Telegram не подтвердил отзыв приглашения.")
        except TelegramBadRequest as exc:
            if not _invite_already_removed(exc):
                invite_error = exc
        except Exception as exc:
            invite_error = exc
        # A link failure does not delay revoking existing membership; record
        # success only after both parts are settled, so the link is retried.
        removed = False
        if not protected and grant.status != "issued":
            member = await bot.get_chat_member(chat_id=chat_id, user_id=lead.telegram_id)
            if _is_chat_member(member):
                if not await bot.ban_chat_member(
                    chat_id=chat_id, user_id=lead.telegram_id, until_date=timedelta(seconds=90),
                ):
                    raise ChatAccessError("Telegram не подтвердил удаление участника.")
                member = await bot.get_chat_member(chat_id=chat_id, user_id=lead.telegram_id)
                if _is_chat_member(member):
                    raise ChatAccessError("Telegram всё ещё показывает участника в чате.")
                removed = True
        if invite_error:
            raise ChatAccessError("Не подтверждён отзыв приглашения Telegram.") from invite_error
        grant.status = "revoked" if grant.status == "revoking" else "expired"
        await session.commit()
        return lead.telegram_id if removed else None




async def revoke_telegram_chat_grants(token_enc, grants, http_session):
    if not grants:
        return 0, 0
    if not token_enc:
        return 0, len(grants)
    try:
        bot = Bot(token=crypto.decrypt(token_enc), session=http_session)
    except Exception:
        return 0, len(grants)
    removed = pending = 0
    try:
        for grant in grants:
            try:
                removed += int(await expire_telegram_chat_grant(bot, grant) is not None)
            except Exception:
                pending += 1
                logger.warning("Отзыв Telegram будет повторён: grant_id=%s", grant.id)
    finally:
        if http_session is None:
            await bot.session.close()
    return removed, pending


def chat_delivery_success_text(tariff: dict, invite_link: str) -> str:
    """Single-link backward-compatible variant."""
    return chat_delivery_success_text_multi(tariff, [invite_link])


def chat_delivery_success_text_multi(tariff: dict, invite_links: List[str]) -> str:
    title = escape(str(tariff.get("name", "Тариф")))
    if len(invite_links) == 1:
        link_block = f'<a href="{escape(invite_links[0], quote=True)}">Вступить в закрытый чат</a>'
        note = "Откройте ссылку и отправьте заявку с того же аккаунта, которым оплатили доступ. Ссылка действует до 30 минут."
    else:
        lines = "".join(
            f'<a href="{escape(lnk, quote=True)}">Вступить в чат {i + 1}</a>\n'
            for i, lnk in enumerate(invite_links)
        )
        link_block = lines.rstrip()
        note = "Отправьте заявки с того же аккаунта, которым оплатили доступ. Ссылки действуют до 30 минут."
    return (
        f"✅ <b>Оплата получена!</b>\n\n"
        f"Доступ к «{title}» активирован.\n"
        f"{link_block}\n\n"
        f"{note}"
    )
