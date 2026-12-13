"""Revoke Telegram access issued for a terminated client subscription."""

from datetime import timedelta
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest

from database.requests.chat_access_rq import mark_chat_access_grant_revoked
from services.security import crypto

logger = logging.getLogger(__name__)


async def revoke_subscription_chat_access(token_enc, telegram_id, grants, protected_chats, session):
    if not grants:
        return 0, 0
    if not token_enc or not telegram_id:
        return 0, len(grants)

    removed_chats = set()
    failed = 0
    try:
        bot = Bot(token=crypto.decrypt(token_enc), session=session)
    except Exception as exc:
        logger.warning("Не удалось открыть сессию бота для отзыва доступа: %s", type(exc).__name__)
        return 0, len(grants)
    try:
        for grant in grants:
            chat_id = int(grant.chat_id) if grant.chat_id.lstrip("-").isdigit() else grant.chat_id
            try:
                try:
                    await bot.revoke_chat_invite_link(chat_id=chat_id, invite_link=grant.invite_link)
                except TelegramBadRequest as exc:
                    # A used or already revoked invite may be reported as expired.
                    if "invite_hash_expired" not in str(exc).casefold():
                        raise
                if grant.chat_id not in protected_chats and grant.chat_id not in removed_chats:
                    await bot.ban_chat_member(
                        chat_id=chat_id, user_id=telegram_id, until_date=timedelta(seconds=90),
                    )
                    removed_chats.add(grant.chat_id)
                await mark_chat_access_grant_revoked(grant.id)
            except Exception as exc:
                logger.warning("Ошибка отзыва доступа по гранту %s: %s", grant.id, type(exc).__name__)
                failed += 1
    finally:
        if session is None:
            await bot.session.close()
    return len(removed_chats), failed
