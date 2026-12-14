"""Connected private-chat targets available for a client's tariffs."""

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from database.models import ConnectedChat, async_session


async def upsert_connected_chat(*, bot_id: int, chat_id: str, title: str, chat_type: str) -> ConnectedChat:
    async with async_session() as session:
        statement = insert(ConnectedChat).values(
            bot_id=bot_id,
            chat_id=str(chat_id),
            title=title or "Без названия",
            chat_type=chat_type,
        )
        chat = await session.scalar(
            statement.on_conflict_do_update(
                index_elements=[ConnectedChat.bot_id, ConnectedChat.chat_id],
                set_={"title": title or ConnectedChat.title, "chat_type": chat_type},
            ).returning(ConnectedChat)
        )
        await session.commit()
        return chat


async def list_connected_chats(bot_id: int) -> list[ConnectedChat]:
    async with async_session() as session:
        result = await session.scalars(
            select(ConnectedChat).where(ConnectedChat.bot_id == bot_id).order_by(ConnectedChat.connected_at.desc())
        )
        return list(result)


async def delete_connected_chat(bot_id: int, chat_id: str) -> bool:
    async with async_session() as session:
        chat = await session.scalar(
            select(ConnectedChat).where(ConnectedChat.bot_id == bot_id, ConnectedChat.chat_id == chat_id)
        )
        if chat:
            await session.delete(chat)
            await session.commit()
            return True
        return False
