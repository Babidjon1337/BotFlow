"""MAX bot setup and authenticated update ingress."""

from hmac import compare_digest
from secrets import token_urlsafe
from urllib.parse import quote, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, SecretStr

from api_router import get_owned_bot, get_scoped_admin_bot
from config import WEBHOOK_URL
from database.models import BotConfig
from database.requests.bot_rq import get_bot_by_id
from database.requests.connected_chat_rq import delete_connected_chat, upsert_connected_chat
from database.requests.max_bot_rq import (
    MaxBotConnectionConflict,
    get_max_bot_connection,
    save_max_bot_connection,
)
from limiter import limiter
from services.max_api import MaxAPI, MaxAPIError, MaxTLSConfigError
from services.security import crypto

max_router = APIRouter()

CHAT_UPDATES = ["bot_added", "bot_removed", "bot_admin_permissions_changed", "chat_title_changed"]
DIALOG_UPDATES = ["bot_started", "message_created", "message_callback"]


class MaxConnectionRequest(BaseModel):
    token: SecretStr


class MaxConnectionResponse(BaseModel):
    connected: bool
    maxBotId: str | None


class MaxConnectionResult(MaxConnectionResponse):
    botId: int
    username: str | None
    botUrl: str | None


MAX_WORKSPACE_UNAVAILABLE = "Этот бот недоступен. Откройте его из списка «Мои боты»."


async def get_owned_max_bot(bot_id: int, request: Request) -> BotConfig:
    bot = await get_owned_bot(bot_id, request)
    if bot.owner_id != request.state.db_user.id:
        raise HTTPException(status_code=404, detail="Бот не найден")
    return bot


@max_router.get("/api/bots/{bot_id}/max", response_model=MaxConnectionResponse)
async def get_max_connection(bot_id: int, request: Request):
    await get_owned_max_bot(bot_id, request)
    connection = await get_max_bot_connection(bot_id)
    return MaxConnectionResponse(
        connected=connection is not None,
        maxBotId=str(connection.max_bot_id) if connection is not None else None,
    )


@max_router.post("/api/bots/{bot_id}/max", response_model=MaxConnectionResult)
async def connect_max(bot_id: int, request: Request, body: MaxConnectionRequest):
    try:
        bot = await get_owned_max_bot(bot_id, request)
    except HTTPException as exc:
        if exc.status_code == 404:
            raise HTTPException(404, MAX_WORKSPACE_UNAVAILABLE) from None
        raise
    return await _connect_max(bot, body)


@max_router.post(
    "/api/admin/users/{user_id}/bots/{bot_id}/integrations/max",
    response_model=MaxConnectionResult,
)
async def admin_connect_max(user_id: int, bot_id: int, request: Request, body: MaxConnectionRequest):
    admin, bot = await get_scoped_admin_bot(user_id, bot_id, request)
    return await _connect_max(bot, body, admin_actor_telegram_id=admin.telegram_id)


async def _connect_max(
    bot: BotConfig, body: MaxConnectionRequest, *, admin_actor_telegram_id: int | None = None,
) -> MaxConnectionResult:
    bot_id = bot.id
    if bot.platform != "max":
        raise HTTPException(409, "Для MAX создайте отдельного бота. Мессенджер изменить нельзя.")
    if bot.tg_bot_id is not None or bot.bot_token_enc:
        raise HTTPException(status_code=409, detail="К этому боту уже подключён Telegram.")
    if bot.status == "archived":
        raise HTTPException(status_code=409, detail="Бот находится в архиве.")

    token = body.token.get_secret_value().strip()
    if not token or len(token) > 1024 or any(not 33 <= ord(char) <= 126 for char in token):
        raise HTTPException(status_code=400, detail="Проверьте токен бота MAX.")
    base_url = urlsplit(WEBHOOK_URL or "")
    if base_url.scheme != "https" or not base_url.hostname:
        raise HTTPException(status_code=503, detail="Адрес вебхука MAX не настроен.")

    api = MaxAPI(token)
    try:
        identity = await api.get_me()
    except MaxTLSConfigError:
        raise HTTPException(
            503, "Сервер BotFlow не смог загрузить сертификат MAX. Сообщите в поддержку BotFlow.",
        ) from None
    except MaxAPIError as exc:
        errors = {
            400: (400, "MAX отклонил запрос. Скопируйте токен из настроек нужного бота MAX."),
            401: (400, "Токен MAX недействителен. Скопируйте действующий токен из настроек бота."),
            403: (400, "MAX не разрешил проверить бота. Проверьте его статус в кабинете MAX."),
            404: (502, "MAX не нашёл бота по этому токену. Проверьте бота в кабинете MAX и скопируйте токен заново."),
            429: (502, "MAX временно ограничил запросы. Повторите подключение чуть позже."),
        }
        status, message = errors.get(
            exc.status_code, (502, "MAX не подтвердил данные бота. Повторите подключение позже."),
        )
        raise HTTPException(status, message) from None
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Не удалось связаться с MAX.") from None

    max_bot_id = identity.get("user_id")
    if type(max_bot_id) is not int or not 0 < max_bot_id < 2**63 or identity.get("is_bot") is not True:
        raise HTTPException(status_code=502, detail="MAX вернул неполные данные бота.")
    username = identity.get("username")
    username = username.strip().lstrip("@")[:255] if isinstance(username, str) else None
    username = username or None

    webhook_url = f"{WEBHOOK_URL.rstrip('/')}/webhook/max/{bot_id}"

    async def subscribe(secret: str) -> None:
        await api.set_webhook(webhook_url, secret, DIALOG_UPDATES + CHAT_UPDATES)

    try:
        connection = await save_max_bot_connection(
            bot_id=bot_id,
            owner_id=bot.owner_id,
            max_bot_id=max_bot_id,
            token=token,
            webhook_secret=token_urlsafe(32),
            username=username,
            subscribe=subscribe,
            admin_actor_telegram_id=admin_actor_telegram_id,
        )
    except MaxBotConnectionConflict:
        raise HTTPException(status_code=409, detail="У бота или токена MAX уже есть подключение.") from None
    except (MaxAPIError, httpx.HTTPError):
        raise HTTPException(
            502, "MAX распознал бота, но не принял вебхук. Новый токен не сохранён. Повторите позже.",
        ) from None

    if connection is None:
        raise HTTPException(404, MAX_WORKSPACE_UNAVAILABLE)
    return MaxConnectionResult(
        connected=True, botId=bot_id, maxBotId=str(connection.max_bot_id), username=username,
        botUrl=f"https://max.ru/{quote(username, safe='')}" if username else None,
    )


@max_router.post("/webhook/max/{bot_id}")
@limiter.exempt
async def max_webhook(bot_id: int, request: Request):
    connection = await get_max_bot_connection(bot_id)
    received_secret = request.headers.get("X-Max-Bot-Api-Secret", "")
    if connection is None or not compare_digest(
        received_secret.encode(), crypto.decrypt(connection.webhook_secret_enc).encode()
    ):
        raise HTTPException(status_code=403, detail="Недействительный секрет вебхука.")

    try:
        update = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Некорректное обновление MAX.") from None
    if not isinstance(update, dict):
        raise HTTPException(status_code=400, detail="Некорректное обновление MAX.")

    bot = await get_bot_by_id(bot_id)
    if bot is None or bot.platform != "max" or bot.status == "archived":
        return {"status": "ok"}

    update_type = update.get("update_type")
    if update_type in CHAT_UPDATES:
        chat_id = update.get("chat_id")
        if type(chat_id) is int and chat_id != 0:
            if update_type == "bot_removed":
                await delete_connected_chat(bot_id, str(chat_id))
            else:
                await register_max_chat(bot_id, chat_id, update, connection.token_enc)
    elif update_type in DIALOG_UPDATES and bot.status == "active":
        from services.max_dialog import handle_update

        await handle_update(bot, update, getattr(request.app.state, "session", None))
    return {"status": "ok"}


async def register_max_chat(bot_id: int, chat_id: int, update: dict, token_enc: bytes):
    try:
        chat = await MaxAPI(crypto.decrypt(token_enc)).get_chat(chat_id)
    except MaxAPIError as exc:
        if exc.status_code not in {403, 404}:
            raise HTTPException(status_code=502, detail="Не удалось получить сведения о чате MAX.") from None
        if update["update_type"] != "bot_added":
            return
        # A newly added bot may not have admin access until the owner grants it.
        chat = {}
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Не удалось получить сведения о чате MAX.") from None

    if chat.get("type") == "dialog":
        return
    title = chat.get("title") or update.get("title")
    await upsert_connected_chat(
        bot_id=bot_id,
        chat_id=str(chat_id),
        title=title[:255] if isinstance(title, str) else "",
        chat_type="channel" if chat.get("type") == "channel" or update.get("is_channel") is True else "group",
    )
