"""Native rich message presentation for the private BotFlow managing bot."""
import asyncio
import os
from pathlib import Path
from typing import Literal

from aiogram.exceptions import TelegramBadRequest, TelegramNotFound
from aiogram.methods import SendRichMessage
from aiogram.types import BufferedInputFile, InlineKeyboardMarkup, InputMediaPhoto, InputRichMessage, InputRichMessageMedia, Message

from loggers import logger

_IMAGE = Path(__file__).resolve().parents[1] / "assets" / "botflow-get-started.jpg"
_START_NEW = (
    "<h1>Привет! 👋</h1><p><b>Добро пожаловать в BotFlow.</b> "
    "Здесь можно создать бота для Telegram или MAX, настроить продажи и принимать оплату без кода.</p><hr/>"
    "<h3>Начнём с трёх шагов</h3><ol>"
    "<li>🔌 Подключите своего бота.</li><li>🧩 Соберите сценарий и тарифы.</li>"
    "<li>🚀 Настройте оплату и запустите.</li></ol><footer>Начните с черновика — всё можно настроить постепенно.</footer>"
)
_START_RETURN = (
    "<h1>С возвращением! 👋</h1><p>Ваши боты и черновики ждут вас.</p><hr/>"
    "<h3>Продолжим работу?</h3><ul>"
    "<li>🔌 Создайте нового бота или откройте существующего.</li>"
    "<li>🧩 Измените сценарий, материалы и тарифы.</li>"
    "<li>🚀 Проверьте интеграции перед запуском.</li></ul><footer>BotFlow · Конструктор ботов</footer>"
)
_HELP = (
    "<h1>Давайте запустим вашего бота!</h1><p>От подключения до первых продаж — три простых шага.</p><hr/>"
    "<ol><li>🔌 <b>Подключите бота.</b> Выберите Telegram или MAX в «Интеграциях».</li>"
    "<li>🧩 <b>Соберите сценарий.</b> Добавьте приветствие, кнопки, тариф и способ оплаты.</li>"
    "<li>🚀 <b>Проверьте и запустите.</b> Сохраните изменения и нажмите «Запустить бота».</li></ol>"
    "<footer>BotFlow проверит настройки перед запуском.</footer>"
)


def presentation_mode() -> str:
    """Rich by default; the legacy widget remains available only by opt-in."""
    mode = os.getenv("BOTFLOW_PRESENTATION_MODE", "rich")
    return mode if mode in {"rich", "widget", "plain"} else "plain"


async def _content(kind: Literal["start", "help"], new: bool) -> InputRichMessage:
    if kind == "start":
        return InputRichMessage(html=_START_NEW if new else _START_RETURN, skip_entity_detection=True)
    # The optional help artwork is the existing local bundled JPEG, never an external URL.
    try:
        data = await asyncio.to_thread(_IMAGE.read_bytes)
        if 0 < len(data) <= 1024 * 1024 and data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"):
            banner = InputRichMessageMedia(id="help-banner",
                media=InputMediaPhoto(media=BufferedInputFile(data, filename="botflow-get-started.jpg")))
            return InputRichMessage(html='<img src="tg://photo?id=help-banner"/>'+_HELP,
                                    media=[banner], skip_entity_detection=True)
    except OSError:
        pass
    return InputRichMessage(html=_HELP, skip_entity_detection=True)


async def try_rich_card(message: Message, *, main_bot_id: int,
                        kind: Literal["start", "help"], new: bool = False,
                        keyboard: InlineKeyboardMarkup) -> bool:
    """False on no attempt or definitive rejection; never resend ambiguous delivery."""
    if presentation_mode() != "rich" or kind not in {"start", "help"} or not message.bot or message.bot.id != main_bot_id or message.chat.type != "private":
        return False
    content = await _content(kind, new)
    method = SendRichMessage(chat_id=message.chat.id, rich_message=content, reply_markup=keyboard,
                             message_thread_id=message.message_thread_id if message.is_topic_message else None)
    try:
        result = await message.bot(method)
    except TelegramNotFound:
        logger.warning("BOTFLOW_RICH_FALLBACK card=%s reason=TELEGRAM_NOT_FOUND", kind)
        return False
    except TelegramBadRequest:
        logger.warning("BOTFLOW_RICH_FALLBACK card=%s reason=TELEGRAM_BAD_REQUEST", kind)
        return False
    except Exception:
        logger.warning("BOTFLOW_RICH_NO_RETRY card=%s reason=DELIVERY_UNCONFIRMED", kind)
        return True
    logger.info("BOTFLOW_RICH_ACK card=%s rich_confirmed=%s", kind,
                int(isinstance(result, Message) and result.rich_message is not None))
    return True
