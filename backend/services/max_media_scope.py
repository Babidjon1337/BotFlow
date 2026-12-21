"""Translate bot-owned MediaAsset rows, never raw editor attachment tokens or URLs."""
from uuid import UUID

from services.max_media_upload import attachments_for, valid_token

KINDS = {"photo": "image", "video": "video", "audio": "audio", "document": "file"}
MIMES = {"photo": {"image/jpeg","image/png"}, "video":{"video/mp4"}, "audio":{"audio/mpeg"},
         "document":{"application/pdf","text/plain"}}
COMBO_ERROR = "MAX: отправляйте один документ отдельно от других файлов, а аудио отдельно и без кнопки."


def db_attachment(asset):
    kind = KINDS.get(asset.media_type)
    ref = asset.telegram_file_id
    if (not kind or asset.mime_type not in MIMES[asset.media_type] or not isinstance(ref, str)
            or not ref.startswith("max:") or not valid_token(ref[4:])):
        raise ValueError("Вложение MAX недоступно у выбранного бота")
    return kind, ref[4:]


def checked_combo(typed, *, keyboard):
    try:
        if len(typed) > 10:
            raise ValueError()
        attachments_for(typed, keyboard)
    except ValueError:
        raise ValueError(COMBO_ERROR) from None


def val(item, camel, snake):
    return item.get(camel, item.get(snake)) if isinstance(item, dict) else getattr(item, snake, None)


async def node_attachments(bot_id, node, *, keyboard=True):
    from database.requests.media_rq import get_bot_media_asset
    node_id=val(node,"id","id")
    items=list(val(node,"mediaAssets","media_assets") or [])
    if not items and val(node,"mediaFileId","media_file_id"):
        items=[node]
    if len(items)>10:
        raise ValueError("В одном сообщении допускается до 10 вложений.")
    typed=[]
    for item in items:
        ref=val(item,"mediaFileId","media_file_id"); local=val(item,"mediaAssetId","media_asset_id")
        if not isinstance(ref,str) or not ref.startswith("max:"):
            raise ValueError("Нет ссылки на вложение этого бота")
        try:
            uid=UUID(ref[4:])
        except ValueError:
            raise ValueError("Некорректная ссылка на вложение") from None
        if local and str(local) != str(uid):
            raise ValueError("Ссылка на вложение не совпадает")
        asset=await get_bot_media_asset(bot_id,uid)
        if not asset or asset.node_id!=node_id:
            raise ValueError("Вложение принадлежит другому сообщению или недоступно")
        typed.append(db_attachment(asset))
    checked_combo(typed,keyboard=keyboard)
    return typed


async def send_attachments(api,user_id,text,buttons,typed):
    checked_combo(typed, keyboard=bool(buttons))
    if not typed:
        return await api.send_message(user_id,text,buttons=buttons)
    if all(kind=="image" for kind,_ in typed):
        return await api.send_message(user_id,text,buttons=buttons,image_tokens=[token for _,token in typed])
    return await api.send_message(user_id,text,buttons=buttons,media_tokens=typed)
