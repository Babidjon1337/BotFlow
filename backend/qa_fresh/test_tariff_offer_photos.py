"""Owner upload → save → customer offer, network disabled; no actual billing or sending."""
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from uuid import uuid4

import aiogram
import pytest
from sqlalchemy import func, select

from conftest import headers
from test_dashboard_journeys import draft, OWNER, OTHER, want
from database.models import BotConfig, ClientPayment, Lead, MaxBotConnection
from services import max_access, max_dialog
from services.max_api import MaxAPIError
from services.security import crypto
from handlers import user_bot

pytestmark = pytest.mark.anyio
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010804000000b51c0c020000000b4944415478da6364f80f00010501012718e3660000000049454e44ae426082")


async def setup(qa, mp, platform, *, old=False):
    a = await draft(qa, platform)
    bid = a["id"]
    async with qa.db.begin() as s:
        cfg = await s.get(BotConfig, bid)
        cfg.media_sync_done = True
        cfg.status = "active"
        cfg.username = "test_offline_bot"
        cfg.funnel_schema = {"nodes":{"node_checkout":{"id":"payment"}}} if old else {
            "version":2,"nodes":[{"id":"start","step":"Старт","kind":"message","content":"Start","buttonText":"Next"},
                                  {"id":"payment","step":"Тарифы","kind":"payment","content":"Offer","tariffs":[]}]}
        if platform == "telegram":
            cfg.tg_bot_id = 661111
            cfg.bot_token_enc = crypto.encrypt("661111:fake_offline")
        else:
            s.add(MaxBotConnection(bot_id=bid, max_bot_id=551111, token_enc=crypto.encrypt("fake"),
                                   webhook_secret_enc=crypto.encrypt("fake")))
        s.add(Lead(bot_id=bid, telegram_id=80802, agreed_to_tos=True))
    fake = NS(id=661111, upload_image=AsyncMock(return_value="fixture-provider-image"),
              answer_callback=AsyncMock(), send_message=AsyncMock(), send_document=AsyncMock(),
              send_photo=AsyncMock(return_value=NS(photo=[NS(file_id="fixture_tg_photo")], message_id=22)),
              delete_message=AsyncMock())
    mp.setattr(max_access, "max_client", AsyncMock(return_value=fake))
    mp.setattr(max_dialog, "max_client", AsyncMock(return_value=fake))
    mp.setattr(aiogram, "Bot", lambda **kw: fake)
    return bid, f"/api/bots/{bid}", fake


async def upload(qa, path, *, target="tariff:new", data=PNG, owner=OWNER, name="offer.png"):
    return await qa.api.post(path + "/media", params={"node_id":target}, headers=headers(owner),
                             files={"file":(name, data, "image/png")})


async def show(qa, platform, bid, t, f):
    async with qa.db() as s:
        cfg = await s.get(BotConfig, bid)
    f.send_photo.reset_mock(); f.send_message.reset_mock()
    if platform == "max":
        await max_dialog.handle_update(cfg, {"update_type":"message_callback",
            "message":{"recipient":{"chat_type":"dialog","user_id":80802}},
            "callback":{"callback_id":"fixture-event","user":{"user_id":80802},"payload":"tariff:"+t["id"]}}, None)
    else:
        await user_bot.process_tariff_choice(NS(bot=f, data="payment_tariff:"+t["id"],
            message=NS(chat=NS(id=80802), delete=AsyncMock()), answer=AsyncMock()))
    assert f.send_message.await_count + f.send_photo.await_count >= 1


@pytest.mark.parametrize("platform", ["max","telegram"])
async def test_photo_create_offer_remove_and_no_charge(qa, monkeypatch, platform):
    bid,p,f = await setup(qa, monkeypatch, platform)
    upload_result = want(await upload(qa,p)); ref = upload_result["fileId"]
    is_max = platform == "max"
    assert (ref == "max:"+upload_result["id"]) if is_max else (ref == "fixture_tg_photo")
    assert "fixture-provider-image" not in repr(upload_result)
    payload = {"name":"Fixture offer", "description":"Before payment", "price":590, "salesMode":"manual",
               "managerUrl":"https://example.test/ask","mediaAssets":[{"mediaAssetId":upload_result["id"]}],"deliverables":[]}
    t = want(await qa.api.post(p+"/tariffs",headers=headers(OWNER),json=payload))
    assert t["mediaAssets"][0]["mediaFileId"] == ref and t["deliverables"] == []
    await show(qa, platform,bid,t,f)
    if is_max:
        args, kw = f.send_message.await_args
        assert args[0] == 80802 and "590" in args[1] and "Before payment" in args[1]
        assert kw["image_tokens"] == ["fixture-provider-image"] and kw["buttons"]
    else:
        kw = f.send_photo.await_args.kwargs
        assert kw["photo"] == ref and "590" in kw["caption"] and kw["reply_markup"]
    # Upload again in the saved tariff, then cancel: current photo stays unchanged.
    want(await upload(qa,p,target="payment:tariff:"+t["id"]))
    read = want(await qa.api.get(p+"/tariffs/"+t["id"],headers=headers(OWNER)))
    assert read["mediaAssets"] == t["mediaAssets"]
    # Simulate the legacy single-file aliases saved by the old scenario editor.
    async with qa.db.begin() as s:
        cfg = await s.get(BotConfig, bid)
        cfg.funnel_schema = {"version":2, "nodes":[{"id":"payment","step":"Тарифы","kind":"payment","content":"Choose",
            "tariffs":[{"id":t["id"], "name":t["name"], "price":590, "mediaType":"photo",
                        "mediaAssetId":upload_result["id"], "mediaFileId":ref}]}]}
    blank = want(await qa.api.put(p+"/tariffs/"+t["id"],headers=headers(OWNER),json={"mediaAssets":[]}))
    assert blank["mediaAssets"] == []
    async with qa.db() as s:
        stored = (await s.get(BotConfig,bid)).funnel_schema["nodes"][0]["tariffs"][0]
        assert not stored.get("mediaFileId") and not stored.get("mediaAssets")
    await show(qa,platform,bid,blank,f)
    assert not f.send_photo.await_count and "image_tokens" not in f.send_message.await_args.kwargs
    async with qa.db() as s:
        assert await s.scalar(select(func.count()).select_from(ClientPayment)) == 0


@pytest.mark.parametrize("platform", ["max","telegram"])
async def test_foreign_asset_and_target_denied_and_legacy_upload(qa,monkeypatch,platform):
    bid,p,f = await setup(qa,monkeypatch,platform,old=True)
    b = await draft(qa, platform, user=OTHER); q = f"/api/bots/{b['id']}"
    foreign = want(await qa.api.post(q+"/tariffs",headers=headers(OTHER),json={"name":"Foreign"}))
    want(await upload(qa,p,target="tariff:"+foreign["id"]),404)
    want(await upload(qa,p,owner=OTHER),404)
    assert not f.send_photo.await_count and not f.upload_image.await_count
    a = want(await upload(qa,p))
    want(await qa.api.put(q+"/tariffs/"+foreign["id"],headers=headers(OTHER),
                          json={"mediaAssets":[{"mediaAssetId":a["id"]}]}),422)
    want(await qa.api.post(p+"/tariffs",headers=headers(OWNER),json={"name":"Bad","mediaAssets":[{"mediaAssetId":str(uuid4())}]}),422)
    want(await qa.api.post(p+"/tariffs",headers=headers(OWNER),json={"name":"Limit","mediaAssets":[{}]*11}),422)
    # Tampered client hints never override what came from the platform for this bot.
    t = want(await qa.api.post(p+"/tariffs",headers=headers(OWNER),json={"name":"Owned","mediaAssets":[
        {"mediaAssetId":a["id"],"mediaFileId":"untrusted", "mediaType":"document"}]}))
    assert t["mediaAssets"][0]["mediaFileId"] == a["fileId"] and t["mediaAssets"][0]["mediaType"] == "photo"


@pytest.mark.parametrize("platform", ["max","telegram"])
async def test_rejected_upload_or_unusable_photo(qa,monkeypatch,platform):
    bid,p,f = await setup(qa,monkeypatch,platform)
    if platform == "max":
        want(await upload(qa,p,data=b"not an image"),415)
        want(await upload(qa,p,data=bytes(10*1024*1024+1)),413)
        assert not f.upload_image.await_count
    else:
        f.send_photo.side_effect = ValueError("fixture provider rejected bytes")
        want(await upload(qa,p,data=b"not an image"),502)
        f.send_photo.side_effect = None
    a = want(await upload(qa,p))
    t = want(await qa.api.post(p+"/tariffs",headers=headers(OWNER),json={"name":"Fixture offer","price":300,
        "salesMode":"manual","mediaAssets":[{"mediaAssetId":a["id"]}]}))
    if platform == "max":
        async def send(*args, **kw):
            if kw.get("image_tokens"):
                raise MaxAPIError("not ready",status_code=400,code="attachment.not.ready")
        f.send_message.side_effect=send
        monkeypatch.setattr(max_dialog,"sleep",AsyncMock())
    else:
        f.send_photo.side_effect=ValueError("photo rejected"); f.send_document.side_effect=ValueError("document rejected")
    await show(qa,platform,bid,t,f)
    args,kw=f.send_message.await_args
    text=args[1] if args else kw["text"]
    assert "Fixture offer" in text and "300" in text and "image_tokens" not in kw
    assert (kw.get("buttons") or kw.get("reply_markup"))


@pytest.mark.parametrize("platform,limit", [("telegram",4096),("max",4000)])
async def test_long_offer_with_photo_readiness_and_platform_bound(platform, limit):
    from services.funnel_readiness import evaluate_funnel_readiness
    nodes = [{"id":"start","step":"Старт","kind":"message","content":"Start","buttonText":"Next"},
             {"id":"payment","step":"Тарифы","kind":"payment","content":"", "tariffs":[
                 {"id":"fixture","name":"A","description":"Z"*2000,"price":0,"mediaFileId":"fixture",
                  "hasDelivery":False}]}]
    def issues():
        return evaluate_funnel_readiness({"version":2,"nodes":nodes},has_payment_provider=True,
                    has_payment_credentials=True,platform=platform).reasons
    assert not any("не помещается" in r for r in issues())
    nodes[1]["content"] = "X" * (limit-2053)
    assert not any("не помещается" in r for r in issues())
    nodes[1]["content"] += "XX"
    assert any("не помещается" in r for r in issues())
