"""Presentation-only help for the private chat with BotFlow's managing bot."""
import asyncio
import os
import zlib
from pathlib import Path

from aiogram.exceptions import TelegramBadRequest, TelegramNotFound
from aiogram.types import BufferedInputFile, InlineKeyboardMarkup, Message

from keyboard.main_kb import main_open_button
from loggers import logger
from services.main_start_card import SendStartWidget
from services.main_rich_card import presentation_mode, try_rich_card

_IMAGE = Path(__file__).resolve().parents[1] / "assets" / "botflow-get-started.jpg"
# Never persist or share this id with a client bot; a new release starts with an empty cache.
_photo_cache: tuple[int, str] | None = None
_HTML = _IMAGE.with_suffix(".html")

HELP_CAPTION = (
    "<b>Как запустить бота</b>\n\n"
    "<b>1. Подключите бота.</b> Выберите Telegram или MAX и подключите бота в «Интеграциях».\n\n"
    "<b>2. Соберите сценарий.</b> Добавьте приветствие и кнопки. Для продаж настройте тариф и способ оплаты.\n\n"
    "<b>3. Проверьте и запустите.</b> Сохраните сценарий и нажмите «Запустить бота». BotFlow проверит настройки."
)


# Plain-text caption is a complete guide for clients that cannot display widgets.
HELP_WIDGET_CAPTION = (
    "1. Подключите бота Telegram или MAX в «Интеграциях».\n"
    "2. Добавьте сценарий, кнопки, тариф и способ оплаты.\n"
    "3. Сохраните и запустите — BotFlow проверит настройки."
)


async def _try_help_widget(message: Message, keyboard: InlineKeyboardMarkup) -> bool:
    if os.getenv("BOTFLOW_HELP_WIDGET", os.getenv("BOTFLOW_START_WIDGET", "1")) != "1":
        logger.info("BOTFLOW_WIDGET_FALLBACK card=help reason=FLAG_DISABLED")
        return False
    try:
        data = await asyncio.to_thread(_HTML.read_bytes)
        if not 0 < len(data) <= 32768 or len(zlib.compress(data, 9)) > 4096:
            logger.warning("BOTFLOW_WIDGET_FALLBACK card=help reason=ASSET_INVALID")
            return False
        document = data.decode("utf-8")
    except (OSError, UnicodeError):
        logger.warning("BOTFLOW_WIDGET_FALLBACK card=help reason=ASSET_INVALID")
        return False
    widget = SendStartWidget(
        chat_id=message.chat.id,
        html=document,
        caption=HELP_WIDGET_CAPTION,
        reply_markup=keyboard,
        allow_queries=False,
        parse_mode=None,
        show_caption_above_media=None,
        protect_content=None,
        message_thread_id=message.message_thread_id if message.is_topic_message else None,
    )
    try:
        await message.bot(widget)
    except TelegramNotFound:
        logger.warning("BOTFLOW_WIDGET_FALLBACK card=help reason=TELEGRAM_NOT_FOUND")
        return False
    except TelegramBadRequest:
        logger.warning("BOTFLOW_WIDGET_FALLBACK card=help reason=TELEGRAM_BAD_REQUEST")
        return False
    except Exception:
        logger.warning("BOTFLOW_WIDGET_NO_RETRY card=help reason=DELIVERY_UNCONFIRMED")
    return True


async def send_get_started(message: Message, *, main_bot_id: int) -> None:
    global _photo_cache
    if not message.bot or message.bot.id != main_bot_id or message.chat.type != "private":
        return

    keyboard = main_open_button(button_text="Открыть конструктор")
    mode = presentation_mode()
    if mode == "rich" and await try_rich_card(message, main_bot_id=main_bot_id, kind="help", keyboard=keyboard):
        return
    if mode == "widget" and await _try_help_widget(message, keyboard):
        return
    options = dict(parse_mode="HTML", reply_markup=keyboard)
    cached = _photo_cache
    photo = None
    try:
        # A local read failure is known to have happened BEFORE attempting a network send.
        if _IMAGE.is_file():
            if cached and cached[0] == main_bot_id:
                photo = cached[1]
            else:
                data = await asyncio.to_thread(_IMAGE.read_bytes)
                if data:
                    photo = BufferedInputFile(data, filename=_IMAGE.name)
    except OSError:
        pass

    if photo is not None:
        try:
            sent = await message.answer_photo(photo=photo, caption=HELP_CAPTION, **options)
        except TelegramBadRequest:
            # One explicit rejection: invalidate only the id we used and deliver the text.
            if isinstance(photo, str) and _photo_cache == cached:
                _photo_cache = None
        except Exception:
            # 429, 5xx, blocking, timeout, transport and decoding errors: no second send.
            logger.warning("BOTFLOW_HELP_NO_RETRY media=photo reason=DELIVERY_UNCONFIRMED")
            return
        else:
            if isinstance(sent, Message) and sent.photo:
                _photo_cache = (main_bot_id, sent.photo[-1].file_id)
            return

    # A missing image or definitive photo rejection cannot discard access to the constructor.
    try:
        await message.answer(HELP_CAPTION, **options)
    except Exception:
        logger.warning("BOTFLOW_HELP_NO_RETRY media=text reason=DELIVERY_UNCONFIRMED")
