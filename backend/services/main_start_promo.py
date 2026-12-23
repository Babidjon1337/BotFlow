"""Optional introductory film before each ordinary start of the private managing bot."""
import asyncio
import hashlib
from pathlib import Path

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import BufferedInputFile, Message

from loggers import logger

_VIDEO = Path(__file__).resolve().parents[1] / "assets" / "botflow-start-promo.mp4"
CAPTION = ("Примеры в ролике: продажа доступа в Telegram и файлов в MAX. "
           "Цифровые товары внутри Telegram оплачиваются через Telegram Stars.")
# Bot-specific Telegram file_id, scoped to the exact content bytes. Do not write
# to the release or store a guessed ID. The sole managing bot and immutable
# release asset share one upload lock in the application event loop.
_video_cache: tuple[int, str, str] | None = None
_upload_lock = asyncio.Lock()
_UPLOAD_WAIT_SECONDS = 10.0


async def send_start_promo(message: Message, *, main_bot_id: int) -> None:
    global _video_cache

    if (not message.bot or message.bot.id != main_bot_id
            or getattr(getattr(message, "chat", None), "type", None) != "private"):
        return
    try:
        # Use the same immutable bytes for the fingerprint and the upload.
        data = await asyncio.to_thread(_VIDEO.read_bytes)
        if not 0 < len(data) <= 50 * 1024 * 1024:
            return
        digest = hashlib.sha256(data).hexdigest()
    except OSError:
        return
    key = (main_bot_id, digest)
    options = dict(caption=CAPTION, parse_mode=None, supports_streaming=True)
    # Cache hits never queue behind other deliveries. Only a cache miss or
    # definitive stale rejection enters the upload critical section.
    for _ in range(2):
        cached = _video_cache
        if cached and cached[:2] == key:
            try:
                await message.answer_video(video=cached[2], **options)
            except TelegramBadRequest:
                # A concurrent request may already have refreshed the cache.
                if _video_cache == cached:
                    _video_cache = None
            except Exception:
                logger.warning("BOTFLOW_PROMO_NO_RETRY reason=DELIVERY_UNCONFIRMED")
                return
            else:
                return

        try:
            await asyncio.wait_for(_upload_lock.acquire(), timeout=_UPLOAD_WAIT_SECONDS)
        except asyncio.TimeoutError:
            # Never keep an owner waiting indefinitely for another chat's upload.
            logger.info("BOTFLOW_PROMO_SKIPPED reason=UPLOAD_BUSY")
            return
        try:
            cached = _video_cache
            if cached and cached[:2] == key:
                # Release before a normal cached send. Bound the recovery loop.
                continue
            try:
                sent = await message.answer_video(
                    video=BufferedInputFile(data, filename="botflow-start-promo.mp4"), **options,
                )
            except TelegramBadRequest:
                logger.warning("BOTFLOW_PROMO_SKIPPED reason=TELEGRAM_BAD_REQUEST")
            except Exception:
                logger.warning("BOTFLOW_PROMO_NO_RETRY reason=DELIVERY_UNCONFIRMED")
            else:
                if isinstance(sent, Message) and sent.video and sent.video.file_id:
                    _video_cache = (*key, sent.video.file_id)
            return
        finally:
            _upload_lock.release()
    logger.info("BOTFLOW_PROMO_SKIPPED reason=CACHE_CHANGED")
