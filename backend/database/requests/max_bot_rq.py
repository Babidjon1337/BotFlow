from collections.abc import Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import load_only

from database.models import AdminAuditLog, BotConfig, MaxBotConnection, async_session
from services.security import crypto


class MaxBotConnectionConflict(Exception):
    """The MAX bot or the BotConfig already has a different connection."""


async def get_max_bot_connection(bot_id: int) -> MaxBotConnection | None:
    async with async_session() as session:
        return await session.get(MaxBotConnection, bot_id)


async def get_max_bot_connection_by_max_id(max_bot_id: int) -> MaxBotConnection | None:
    async with async_session() as session:
        return await session.scalar(
            select(MaxBotConnection).where(MaxBotConnection.max_bot_id == max_bot_id)
        )


async def save_max_bot_connection(
    *,
    bot_id: int,
    owner_id: int,
    max_bot_id: int,
    token: str,
    webhook_secret: str,
    username: str | None = None,
    subscribe: Callable[[str], Awaitable[None]] | None = None,
    admin_actor_telegram_id: int | None = None,
) -> MaxBotConnection | None:
    """Attach or rotate credentials for a verified MAX bot owned by this account."""
    if not token or not webhook_secret:
        raise ValueError("MAX token and webhook secret are required")

    async with async_session() as session:
        async with session.begin():
            bot = await session.scalar(
                select(BotConfig)
                .options(
                    load_only(
                        BotConfig.platform, BotConfig.tg_bot_id, BotConfig.bot_token_enc, BotConfig.status
                    )
                )
                .where(BotConfig.id == bot_id, BotConfig.owner_id == owner_id)
                .with_for_update()
            )
            if bot is None:
                return None
            if bot.platform != "max":
                raise MaxBotConnectionConflict("MAX credentials require a MAX bot")
            if bot.tg_bot_id is not None or bot.bot_token_enc:
                raise MaxBotConnectionConflict("Bot already has a Telegram connection")
            if bot.status == "archived":
                raise MaxBotConnectionConflict("Archived bot cannot be connected")

            connection = await session.get(MaxBotConnection, bot_id)
            if connection is not None and connection.max_bot_id != max_bot_id:
                raise MaxBotConnectionConflict("Bot already has a different MAX connection")

            token_enc = crypto.encrypt(token)
            if connection is None:
                connection = await session.scalar(
                    insert(MaxBotConnection)
                    .values(
                        bot_id=bot_id,
                        max_bot_id=max_bot_id,
                        token_enc=token_enc,
                        webhook_secret_enc=crypto.encrypt(webhook_secret),
                    )
                    .on_conflict_do_nothing(index_elements=[MaxBotConnection.max_bot_id])
                    .returning(MaxBotConnection)
                )
                if connection is None:
                    raise MaxBotConnectionConflict("MAX bot is already connected to another bot")
            else:
                webhook_secret = crypto.decrypt(connection.webhook_secret_enc)
                connection.token_enc = token_enc

            bot.username = username[:255] if username else None
            bot.media_sync_done = True
            await session.flush()
            if subscribe is not None:
                await subscribe(webhook_secret)
            if admin_actor_telegram_id is not None:
                session.add(AdminAuditLog(
                    actor_telegram_id=admin_actor_telegram_id,
                    action="bot_max_connection_changed", target_type="bot", target_id=str(bot_id),
                    details={"owner_id": owner_id, "platform": "max"},
                ))
            return connection
