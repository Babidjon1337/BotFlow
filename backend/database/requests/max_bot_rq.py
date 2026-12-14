from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from database.models import BotConfig, MaxBotConnection, async_session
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
) -> MaxBotConnection | None:
    """Attach or rotate credentials for a verified MAX bot owned by this account."""
    if not token or not webhook_secret:
        raise ValueError("MAX token and webhook secret are required")

    async with async_session() as session:
        async with session.begin():
            owned_bot_id = await session.scalar(
                select(BotConfig.id)
                .where(BotConfig.id == bot_id, BotConfig.owner_id == owner_id)
                .with_for_update()
            )
            if owned_bot_id is None:
                return None

            connection = await session.get(MaxBotConnection, bot_id)
            if connection is not None and connection.max_bot_id != max_bot_id:
                raise MaxBotConnectionConflict("Bot already has a different MAX connection")

            token_enc = crypto.encrypt(token)
            webhook_secret_enc = crypto.encrypt(webhook_secret)
            if connection is not None:
                connection.token_enc = token_enc
                connection.webhook_secret_enc = webhook_secret_enc
                return connection

            connection = await session.scalar(
                insert(MaxBotConnection)
                .values(
                    bot_id=bot_id,
                    max_bot_id=max_bot_id,
                    token_enc=token_enc,
                    webhook_secret_enc=webhook_secret_enc,
                )
                .on_conflict_do_nothing(index_elements=[MaxBotConnection.max_bot_id])
                .returning(MaxBotConnection)
            )
            if connection is None:
                raise MaxBotConnectionConflict("MAX bot is already connected to another bot")
            return connection
