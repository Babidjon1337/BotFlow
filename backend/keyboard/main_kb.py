from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from config import WEBAPP_URL


def main_open_button(*, help_button: bool = False) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="Открыть BotFlow", web_app=WebAppInfo(url=WEBAPP_URL))]]
    if help_button:
        rows.append([InlineKeyboardButton(text="Как начать", callback_data="main_video_learning")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
