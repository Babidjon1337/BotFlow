from pathlib import Path

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import CommandObject, CommandStart
from aiogram.types import CallbackQuery, FSInputFile, Message

from config import MAIN_BOT_TG_ID
from database.requests import create_user_if_not_exists, get_user_by_tg_id
from keyboard.main_kb import main_open_button
from loggers import logger

main_bot_router = Router()
main_bot_router.message.filter(F.bot.id == MAIN_BOT_TG_ID)


@main_bot_router.message(CommandStart())
async def start_command_handler(message: Message, command: CommandObject | None = None):
    if not message.from_user:
        return

    # Admin gift links keep their separate redemption flow.
    payload = (command.args or "").strip() if command else ""
    if payload.lower().startswith("gl_"):
        from database.requests.access_link_rq import redeem_access_link

        ok, text = await redeem_access_link(payload[3:], message.from_user.id)
        await message.answer(text, parse_mode="HTML")
        if ok:
            await create_user_if_not_exists(message.from_user.id)
            return

    # Customer-configured greetings are handled by the individual client bots.
    try:
        user = await get_user_by_tg_id(message.from_user.id)
        if user is None:
            await create_user_if_not_exists(message.from_user.id)
    except Exception:
        logger.exception("Не удалось открыть аккаунт главного бота: %s", message.from_user.id)
        await message.answer("Не удалось открыть аккаунт. Попробуйте ещё раз через минуту.")
        return

    if user is not None:
        await message.answer(
            "Откройте своих ботов или продолжите настройку черновика.",
            reply_markup=main_open_button(help_button=True),
        )
        return

    await _welcome_new_owner(message)


_WELCOME_IMAGE = Path(__file__).resolve().parents[1] / "assets" / "botflow-start.jpg"
_WELCOME_TEXT = (
    "<b>Добро пожаловать в BotFlow</b>\n\n"
    "Соберите бота для Telegram или MAX. Покажите товары или услуги и выберите способ "
    "приёма заказов: через менеджера или с онлайн-оплатой.\n\n"
    "1. Выберите мессенджер, создайте черновик и подключите бота.\n"
    "2. Настройте сообщения, кнопки и тарифы.\n"
    "3. Проверьте сценарий и запустите бота.\n\n"
    "Для другого мессенджера понадобится отдельный бот."
)
# Telegram file IDs are bot-specific. Keep only the main bot's ID, in memory
# for this process/release, so a replacement asset can never reuse an old ID.
_welcome_file_id: str | None = None


async def _welcome_new_owner(message: Message) -> None:
    global _welcome_file_id

    options = dict(parse_mode="HTML", reply_markup=main_open_button())
    if message.bot and message.bot.id == MAIN_BOT_TG_ID and _WELCOME_IMAGE.is_file():
        try:
            cached = _welcome_file_id
            if cached:
                try:
                    await message.answer_photo(photo=cached, caption=_WELCOME_TEXT, **options)
                    return
                except TelegramBadRequest:
                    # A different request may have already refreshed the cache.
                    if _welcome_file_id == cached:
                        _welcome_file_id = None
            sent = await message.answer_photo(
                photo=FSInputFile(_WELCOME_IMAGE), caption=_WELCOME_TEXT, **options
            )
            if sent.photo:
                _welcome_file_id = sent.photo[-1].file_id
            return
        except (TelegramAPIError, OSError) as exc:
            logger.warning("Не удалось отправить обложку BotFlow: %s", type(exc).__name__)

    await message.answer(_WELCOME_TEXT, **options)


@main_bot_router.callback_query(F.data == "main_video_learning")
async def main_video_learning_handler(callback_query: CallbackQuery):
    # Keep the old callback working for already delivered welcome messages.
    await callback_query.answer()
    await callback_query.message.answer(
        "<b>Как начать</b>\n\n"
        "1. Создайте черновик и подключите бота Telegram или MAX.\n"
        "2. Настройте сценарий: сообщения, кнопки и тарифы.\n"
        "3. Проверьте готовность и запустите бота.",
        parse_mode="HTML",
        reply_markup=main_open_button(),
    )


@main_bot_router.callback_query(F.data == "main_create_bot")
async def main_create_bot_handler(callback_query: CallbackQuery):
    await callback_query.answer()
    await callback_query.message.answer(
        "Откройте BotFlow, чтобы создать бота или продолжить настройку.",
        reply_markup=main_open_button(),
    )
