"""Presentation-only BotFlow start card; Telegram Bot API 10.4 with native aiogram support and legacy fallback."""
import os
import zlib
from pathlib import Path
from html import escape
from typing import ClassVar

from aiogram.exceptions import TelegramBadRequest, TelegramNotFound
from aiogram.methods.base import TelegramMethod
from aiogram.types import InlineKeyboardMarkup, Message

from loggers import logger

NEW_TITLE = "Бот для продаж"
NEW_BODY = "Подключите бота в Telegram или MAX, соберите сценарий и настройте приём оплаты."
NEW_NOTE = "Без кода · Можно начать с черновика"
NEW_CAPTION = "BotFlow: подключите бота в Telegram или MAX, соберите сценарий и настройте приём оплаты. Начните с черновика."
RETURN_TITLE = "Ваш рабочий кабинет"
RETURN_BODY = "Создайте нового бота или откройте существующего, чтобы изменить сценарий и тарифы."
RETURN_CAPTION = "BotFlow: создайте нового бота или откройте существующего, чтобы изменить сценарий и тарифы."
_ASSETS = Path(__file__).resolve().parents[1] / "assets"


class LegacySendStartWidget(TelegramMethod[Message]):
    __returning__: ClassVar = Message
    __api_method__: ClassVar[str] = "sendWidget"
    chat_id: int
    html: str
    caption: str
    parse_mode: str | None = None
    show_caption_above_media: bool | None = None
    protect_content: bool | None = None
    reply_markup: InlineKeyboardMarkup
    allow_queries: bool = False
    message_thread_id: int | None = None


try:
    from aiogram.methods import SendWidget as SendStartWidget
except ImportError:
    SendStartWidget = LegacySendStartWidget


def card(new: bool) -> tuple[str, str, str]:
    title, body, note, caption = (
        (NEW_TITLE, NEW_BODY, NEW_NOTE, NEW_CAPTION) if new
        else (RETURN_TITLE, RETURN_BODY, "", RETURN_CAPTION)
    )
    html = ""
    try:
        data = (_ASSETS / ("botflow-start-new.html" if new else "botflow-start-return.html")).read_bytes()
        if 0 < len(data) <= 32768 and len(zlib.compress(data, 9)) <= 4096:
            html = data.decode("utf-8")
    except (OSError, UnicodeError):
        pass
    fallback = f"<b>{escape(title)}</b>\n\n{escape(body)}"
    if note:
        fallback += f"\n\n<i>{escape(note)}</i>"
    return html, caption, fallback


async def try_start_widget(message: Message, *, main_bot_id: int, new: bool,
                           keyboard: InlineKeyboardMarkup) -> bool:
    """False means safe to use the normal welcome. Unknown delivery must not cause another send."""
    if os.getenv("BOTFLOW_START_WIDGET", "1") != "1":
        if (message.bot and message.bot.id == main_bot_id
                and getattr(getattr(message, "chat", None), "type", None) == "private"):
            logger.info("BOTFLOW_WIDGET_FALLBACK card=start reason=FLAG_DISABLED")
        return False
    if not message.bot or message.bot.id != main_bot_id or message.chat.type != "private":
        return False

    html, caption, _ = card(new)
    if not html:
        logger.warning("BOTFLOW_WIDGET_FALLBACK card=start reason=ASSET_INVALID")
        return False
    method = SendStartWidget(chat_id=message.chat.id, html=html, caption=caption,
                             reply_markup=keyboard, allow_queries=False,
                             parse_mode=None, show_caption_above_media=None, protect_content=None,
                             message_thread_id=message.message_thread_id if message.is_topic_message else None)
    try:
        # Use the configured aiogram session: never assemble/log URLs containing a token.
        await message.bot(method)
    except TelegramNotFound:
        logger.warning("BOTFLOW_WIDGET_FALLBACK card=start reason=TELEGRAM_NOT_FOUND")
        return False
    except TelegramBadRequest:
        logger.warning("BOTFLOW_WIDGET_FALLBACK card=start reason=TELEGRAM_BAD_REQUEST")
        return False
    except Exception:
        # Timeout, decoding/network failure or any ambiguous result: it might already be visible.
        # Blocked bots, 429 and server errors also must not trigger immediate fallback.
        logger.warning("BOTFLOW_WIDGET_NO_RETRY card=start reason=DELIVERY_UNCONFIRMED")
    return True
