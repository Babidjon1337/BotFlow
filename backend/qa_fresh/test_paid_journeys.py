import asyncio
import hashlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import (
    AnswerCallbackQuery, ApproveChatJoinRequest, BanChatMember, EditMessageText, GetChatMember,
    RevokeChatInviteLink, SendMessage, SendPhoto, SendVideo, SendRichMessage,
)
from aiogram.types import FSInputFile, BufferedInputFile, Message
from sqlalchemy import select

import main
from config import MAIN_BOT_TOKEN, SECRET_KEY
from database.models import BotConfig, ChatAccessGrant, ClientPayment, Lead, PaymentAttempt, Subscription, User
from handlers import main_bot, user_bot
from services import chat_access, payment_fulfillment, recurring_charge, main_start_promo
from services.security import crypto
from test_dashboard_journeys import draft, want, OWNER
from conftest import headers

pytestmark = pytest.mark.anyio
TG_BOT_ID, BUYER = 99110, 99117
SNAPSHOT = {"name":"Fixture club 590", "payment_type":"recurring", "recurring_period":"1_day",
            "deliverables":[{"type":"text","text":"Local PDF instructions"}]}
PAID_PATH = f"/webhook/payments/yookassa/{TG_BOT_ID}"
HOOK_HEADERS = {"X-Telegram-Bot-Api-Secret-Token": SECRET_KEY}


def update(uid, seq, *, text="/sub", callback=None):
    sender = {"id":uid, "is_bot":False, "first_name":"Sample"}
    message = {"message_id":seq,"date":int(datetime.now().timestamp()), "chat":{"id":uid,"type":"private"},
               "from":sender, "text":text, "entities":[{"type":"bot_command","offset":0,"length":len(text)}]}
    if callback:
        return {"update_id":seq, "callback_query":{"id":str(seq),"from":sender,"chat_instance":"test",
                                                    "message":message,"data":callback}}
    return {"update_id":seq,"message":message}


@pytest.fixture
async def messages(qa, monkeypatch):
    outbound = []
    async def transport(bot, method, **_kw):
        outbound.append((bot.id, method))
        if isinstance(method, SendVideo):
            return Message.model_validate({
                "message_id": 321, "date": 1700000000,
                "chat": {"id": method.chat_id, "type": "private"},
                "video": {"file_id": "offline-video-ref", "file_unique_id": "fixture",
                          "width": 1920, "height": 1080, "duration": 19},
            }, context={"bot": bot})
        if isinstance(method, SendRichMessage):
            if transport.rich_reject:
                raise TelegramBadRequest(method=method, message="offline rejection")
            return True
        if isinstance(method, SendPhoto):
            if isinstance(method.photo, FSInputFile):
                raw = b"".join([chunk async for chunk in method.photo.read(bot)])
                assert raw.startswith(b"\xff\xd8") and raw.endswith(b"\xff\xd9")
            return SimpleNamespace(photo=[SimpleNamespace(file_id="offline-image-ref")])
        if isinstance(method, GetChatMember):
            already_removed = any(isinstance(c, BanChatMember) and c.chat_id == method.chat_id
                                  for _bid,c in outbound)
            return SimpleNamespace(status="left" if already_removed else "member")
        if isinstance(method, (SendMessage, EditMessageText, AnswerCallbackQuery, ApproveChatJoinRequest,
                               BanChatMember, RevokeChatInviteLink)):
            return True
        raise AssertionError(f"unhandled offline method {type(method).__name__}")
    transport.close = AsyncMock()
    transport.rich_reject = False
    monkeypatch.setattr(main.app.state,"session",transport,raising=False)
    monkeypatch.setattr(main.app.state,"main_bot",Bot(token=MAIN_BOT_TOKEN,session=transport),raising=False)
    if main_bot.main_bot_router not in main.dp.sub_routers:
        main.dp.include_router(main_bot.main_bot_router)
    if user_bot.user_bot_router not in main.dp.sub_routers:
        main.dp.include_router(user_bot.user_bot_router)
    monkeypatch.setattr(main_bot,"_welcome_file_id",None,raising=False)
    monkeypatch.setattr(main_start_promo,"_video_cache",None)
    monkeypatch.setattr(main_start_promo,"_upload_lock",asyncio.Lock())
    monkeypatch.setattr(main_bot,"_OWNER_START_LOCKS",tuple(asyncio.Lock() for _ in range(64)))
    return outbound


@pytest.fixture
async def shop(qa, messages, monkeypatch):
    bot = await draft(qa)
    bid, initial = bot["id"], uuid4()
    async with qa.db.begin() as s:
        row = await s.get(BotConfig,bid)
        row.tg_bot_id = TG_BOT_ID
        row.username = "offline_buyer_bot"
        row.bot_token_enc = crypto.encrypt(str(TG_BOT_ID)+":synthetic")
        row.payment_provider = "yookassa"
        row.payment_creds_enc = crypto.encrypt(json.dumps({"shop_id":"never_real","secret_key":"fake"}))
        lead = Lead(telegram_id=BUYER,bot_id=bid,agreed_to_tos=True)
        s.add(lead)
        await s.flush()
        s.add(ClientPayment(id=initial,bot_id=bid,lead_id=lead.id,tariff_id="fixture-club",
                            tariff_snapshot=SNAPSHOT,amount=Decimal("590.00"),currency="RUB",
                            provider="yookassa",status="pending",idempotence_key=str(initial)))
        lid = lead.id

    provider = {"paid-original": {"id":"paid-original","status":"succeeded","paid":True,
        "amount":{"value":"590.00","currency":"RUB"},"payment_method":{"id":"offline-bound","saved":True},
        "metadata":{"bot_id":str(bid),"telegram_id":str(BUYER),"client_payment_id":str(initial)}}}
    real = httpx.AsyncClient.get
    async def fake_provider(self,url,*args,**kwargs):
        if str(url).startswith("https://api.yookassa.ru/v3/payments/"):
            pid = str(url).rsplit("/",1)[-1]
            record = provider.get(pid)
            return httpx.Response(200,json=record) if record is not None else httpx.Response(404,json={})
        return await real(self,url,*args,**kwargs)
    monkeypatch.setattr(httpx.AsyncClient,"get",fake_provider)

    return SimpleNamespace(id=bid, initial=initial, lid=lid, provider=provider,
                           hook=f"/webhook/bots/{bid}", msgs=messages)


async def paid(qa,pid):
    return await qa.api.post(PAID_PATH,json={"event":"payment.succeeded","object":{"id":pid}})


@pytest.mark.parametrize("rich_rejected", [False, True])
async def test_signed_main_start_video_first_for_new_and_existing_owners(qa,messages,monkeypatch,rich_rejected):
    monkeypatch.delenv("BOTFLOW_PRESENTATION_MODE", raising=False)
    monkeypatch.setenv("BOTFLOW_START_WIDGET", "0")
    main.app.state.session.rich_reject = rich_rejected
    want(await qa.api.post("/webhook/main",json=update(91000,1,text="/start")),403)
    assert messages == []
    for n, user in enumerate((91000,91000,91001),2):
        want(await qa.api.post("/webhook/main",headers=HOOK_HEADERS,json=update(user,n,text="/start")))
    calls = [method for _,method in messages]
    names = [method.__api_method__ for method in calls]
    if rich_rejected:
        assert names == ["sendVideo","sendRichMessage","sendPhoto","sendVideo","sendRichMessage","sendMessage",
                         "sendVideo","sendRichMessage","sendPhoto"]
        assert isinstance(calls[2].photo, FSInputFile)
        assert calls[8].photo == "offline-image-ref"
        assert "Ваш рабочий кабинет" in calls[5].text
        cards = [calls[1],calls[4],calls[7]]
        visible = [calls[2],calls[5],calls[8]]
        assert all(w.reply_markup == f.reply_markup for w,f in zip(cards,visible))
    else:
        assert names == ["sendVideo","sendRichMessage"]*3
        cards = calls[1::2]
    videos = [method for method in calls if isinstance(method, SendVideo)]
    assert isinstance(videos[0].video, BufferedInputFile)
    assert hashlib.sha256(videos[0].video.data).hexdigest()=="61e6a206179ed35afb0705009b0c90567caf7c05b923a896a7d7eeebe8284bed"
    assert videos[1].video==videos[2].video=="offline-video-ref"
    assert [v.chat_id for v in videos]==[91000,91000,91001]
    assert "Добро пожаловать в BotFlow" in cards[0].rich_message.html and "С возвращением!" in cards[1].rich_message.html and "Добро пожаловать в BotFlow" in cards[2].rich_message.html
    assert all(w.reply_markup.inline_keyboard[0][0].web_app for w in cards)
    async with qa.db() as session:
        owners=(await session.scalars(select(User.telegram_id).where(User.telegram_id.in_([91000,91001])))).all()
    assert sorted(owners)==[91000,91001]


async def test_provider_recheck_payment_duplicate_and_ownership(qa,shop,monkeypatch):
    deliver = AsyncMock()
    monkeypatch.setattr(payment_fulfillment,"send_success_message",deliver)
    want(await paid(qa,"not-found-upstream"),403)
    shop.provider["paid-original"]["amount"]["value"]="589.00"
    want(await paid(qa,"paid-original"),403)
    shop.provider["paid-original"]["amount"]["value"]="590.00"
    for _ in range(2):
        want(await paid(qa,"paid-original"))
    assert deliver.await_count==1
    assert sum(isinstance(m,SendMessage) and "Заказ оплачен" in m.text for _,m in shop.msgs)==1
    async with qa.db() as s:
        bill=await s.get(ClientPayment,shop.initial)
        sub=(await s.scalars(select(Subscription))).one()
        assert bill.status==bill.fulfillment_status==bill.owner_notification_status=="succeeded"
        assert sub.initial_payment_id==bill.id and sub.provider_payment_method_id=="offline-bound"


async def test_fulfillment_failure_does_not_confirm_access_then_retries(qa,shop,monkeypatch):
    deliver = AsyncMock(side_effect=[RuntimeError("simulated channel denial"),None])
    monkeypatch.setattr(payment_fulfillment,"send_success_message",deliver)
    want(await paid(qa,"paid-original"))
    notices=[m.text for _,m in shop.msgs if isinstance(m,SendMessage)]
    assert any("Не оплачивайте повторно" in text for text in notices)
    assert not any("Вступление подтверждено" in text for text in notices)
    async with qa.db.begin() as s:
        p=await s.get(ClientPayment,shop.initial)
        assert p.status=="succeeded" and p.fulfillment_status=="retry"
        p.fulfillment_next_retry_at = datetime.now(timezone.utc)-timedelta(seconds=30)
    for _ in range(2):
        want(await paid(qa,"paid-original"))
    assert deliver.await_count==2
    async with qa.db() as s:
        assert (await s.get(ClientPayment,shop.initial)).fulfillment_status=="succeeded"


async def test_paid_membership_renewal_archived_customer_and_duplicate_callbacks(qa,shop,monkeypatch):
    monkeypatch.setattr(payment_fulfillment,"send_success_message",AsyncMock())
    want(await paid(qa,"paid-original"))
    now=datetime.now(timezone.utc)
    async with qa.db.begin() as s:
        sub=(await s.scalars(select(Subscription))).one()
        sub_id=sub.id
        sub.next_charge_at=now-timedelta(seconds=2)
        p=await s.get(ClientPayment,shop.initial); p.paid_at=now-timedelta(days=1,minutes=1)
        g=ChatAccessGrant(bot_id=shop.id,lead_id=shop.lid,client_payment_id=shop.initial,
                          chat_id="-910",invite_link="https://example.test/test-chat",status="issued",
                          expires_at=now+timedelta(minutes=10))
        s.add(g)
        await s.flush(); gid=g.id

    join = {"update_id": 110, "chat_join_request":{"chat":{"id":-910,"type":"supergroup","title":"Synthetic"},
        "from":{"id":BUYER,"first_name":"Sample","is_bot":False},"user_chat_id":64900,"date":int(now.timestamp()),
        "invite_link":{"invite_link":"https://example.test/test-chat","creator":{"id":TG_BOT_ID,"is_bot":True,"first_name":"Bot"},
                       "creates_join_request":True,"is_primary":False,"is_revoked":False}}}
    want(await qa.api.post(shop.hook,headers=HOOK_HEADERS,json=join))
    assert sum(isinstance(m,ApproveChatJoinRequest) for _,m in shop.msgs)==1
    # Runs the actual scheduler service with only provider and transports replaced.
    monkeypatch.setattr(recurring_charge,"get_payment_provider",lambda _: SimpleNamespace(
        charge_recurring=AsyncMock(return_value=SimpleNamespace(
            status="succeeded", success=True, provider_payment_id="paid-renew", error_code=None,
        )),
    ))
    import aiogram
    native=aiogram.Bot
    async def noop():
        return None
    fake=SimpleNamespace(send_message=AsyncMock(),session=SimpleNamespace(close=noop))
    monkeypatch.setattr(aiogram,"Bot",lambda **_kw:fake)
    # Outbox uses the synthetic transport as it would under the app lifespan.
    local_bot=payment_fulfillment.Bot
    monkeypatch.setattr(payment_fulfillment,"Bot",lambda **kw:local_bot(
        **{**kw,"session":kw.get("session") or main.app.state.session}))
    result,_=await recurring_charge.execute_recurring_charge(sub_id)
    assert result and "590" in fake.send_message.await_args.kwargs["text"]
    assert sum(isinstance(m,SendMessage) and "продление" in m.text.casefold()
               for bid,m in shop.msgs if bid!=TG_BOT_ID)==1
    monkeypatch.setattr(aiogram,"Bot",native)

    async with qa.db.begin() as s:
        attempt=(await s.scalars(select(PaymentAttempt))).one()
        aid=attempt.id
        period=(await s.get(ChatAccessGrant,gid)).expires_at
        assert period > now + timedelta(days=1)
        (await s.get(Lead,shop.lid)).is_archived=True
        s.add(Lead(bot_id=shop.id,telegram_id=BUYER,agreed_to_tos=True))
    shop.provider["paid-renew"]={"id":"paid-renew","status":"succeeded","paid":True,
       "amount":{"value":"590.00","currency":"RUB"},
       "metadata":{"bot_id":str(shop.id),"telegram_id":str(BUYER),
                   "subscription_id":str(sub_id),"attempt_id":str(aid)}}
    for _ in range(2):
        want(await paid(qa,"paid-renew"))
    async with qa.db() as s:
        assert len((await s.scalars(select(ClientPayment))).all())==2
        assert (await s.get(ChatAccessGrant,gid)).expires_at==period
    want(await qa.api.post(shop.hook,headers=HOOK_HEADERS,json=update(BUYER,111)))
    card=[m for _,m in shop.msgs if isinstance(m,SendMessage) and "Подписка:" in m.text][-1]
    assert "590 ₽" in card.text and "Подписка 1 из" not in card.text
    target=card.reply_markup.inline_keyboard[0][0].callback_data
    assert target==f"cancel_sub:{shop.initial}"
    for i in (112,113):
        want(await qa.api.post(shop.hook,headers=HOOK_HEADERS,json=update(BUYER,i,callback=target)))
    assert any(isinstance(m,EditMessageText) and "Отключено" in m.text for _,m in shop.msgs)
    async with qa.db() as s:
        assert (await s.get(Subscription,sub_id)).status=="canceled"
        access=await s.get(ChatAccessGrant,gid)
        assert access.status=="active" and access.expires_at==period
    want(await qa.api.post(shop.hook,headers=HOOK_HEADERS,json=update(BUYER,114,callback=f"resume_sub:{shop.initial}")))
    async with qa.db() as s:
        assert (await s.get(Subscription,sub_id)).status=="active"


async def test_expiry_revokes_only_confirmed_past_due_membership(qa,shop):
    now=datetime.now(timezone.utc)
    async with qa.db.begin() as s:
        p=await s.get(ClientPayment,shop.initial)
        p.status="succeeded"
        g=ChatAccessGrant(bot_id=shop.id,lead_id=shop.lid,client_payment_id=shop.initial,
                          chat_id="-911",invite_link="https://example.test/expired",status="active",
                          expires_at=now-timedelta(minutes=2))
        s.add(g)
        await s.flush()
    bot=Bot(token=f"{TG_BOT_ID}:synthetic",session=main.app.state.session)
    assert await chat_access.expire_telegram_chat_grant(bot,g)==BUYER
    assert sum(isinstance(m,BanChatMember) for _,m in shop.msgs)==1
    assert await chat_access.expire_telegram_chat_grant(bot,g) is None
    assert sum(isinstance(m,BanChatMember) for _,m in shop.msgs)==1



async def test_paid_renewal_with_lost_legacy_original_needs_reconciliation(qa,shop,monkeypatch):
    monkeypatch.setattr(payment_fulfillment,"send_success_message",AsyncMock())
    want(await paid(qa,"paid-original"))
    attempt_id=uuid4()
    async with qa.db.begin() as s:
        sub=(await s.scalars(select(Subscription))).one()
        sub_id=sub.id
        # Older imported datasets can retain the recurring row with NULL initial_payment_id.
        # PostgreSQL permits this via the FK's ON DELETE SET NULL.
        sub.initial_payment_id=None
        await s.delete(await s.get(ClientPayment,shop.initial))
        s.add(PaymentAttempt(id=attempt_id,subscription_id=sub_id,provider="yookassa",
              amount=Decimal("590.00"),currency="RUB",status="pending",idempotency_key=str(attempt_id)))
    shop.provider["paid-without-original"]={
        "id":"paid-without-original","status":"succeeded","paid":True,
        "amount":{"value":"590.00","currency":"RUB"},
        "metadata":{"bot_id":str(shop.id),"telegram_id":str(BUYER),
                    "subscription_id":str(sub_id),"attempt_id":str(attempt_id)},
    }
    want(await paid(qa,"paid-without-original"))
    async with qa.db() as s:
        row=(await s.scalars(select(ClientPayment))).one()
        assert row.status=="succeeded" and row.tariff_snapshot["is_recurring_renewal"]
        assert (await s.get(Subscription,sub_id)).status=="active"
    want(await qa.api.post(shop.hook,headers=HOOK_HEADERS,json=update(BUYER,130)))
    info=[m for bid,m in shop.msgs if bid==TG_BOT_ID and isinstance(m,SendMessage)][-1]
    assert "590" in info.text and "Не оплачивайте повторно" in info.text
    # Without the original payment there must be no synthetic provider binding or invite.
    assert info.reply_markup is None
    want(await qa.api.post(shop.hook,headers=HOOK_HEADERS,json=update(BUYER+1,131)))
    different=[m for bid,m in shop.msgs if bid==TG_BOT_ID and isinstance(m,SendMessage)][-1]
    assert "нет активных" in different.text and "590" not in different.text
    async with qa.db.begin() as s:
        sub=await s.get(Subscription,sub_id)
        sub.status="terminated"
    want(await qa.api.post(shop.hook,headers=HOOK_HEADERS,json=update(BUYER,132)))
    terminated=[m for bid,m in shop.msgs if bid==TG_BOT_ID and isinstance(m,SendMessage)][-1]
    assert "нет активных" in terminated.text and terminated.reply_markup is None



async def test_checkout_pending_retry_reuses_one_provider_order_and_offers_media(qa,shop,monkeypatch):
    from pathlib import Path
    from services import payment_link
    import aiogram
    import api_router
    media=Path("assets/botflow-start.jpg").read_bytes()
    async with qa.db.begin() as s:
        payment=await s.get(ClientPayment,shop.initial)
        payment.tariff_snapshot={**payment.tariff_snapshot,"mediaFileId":"offline-photo","mediaType":"photo"}
    fake_photo=SimpleNamespace(get_file=AsyncMock(return_value=SimpleNamespace(file_path="fixture")),
                                download_file=AsyncMock(side_effect=lambda _p, destination: destination.write(media)))
    monkeypatch.setattr(aiogram,"Bot",lambda **_kw:fake_photo)
    monkeypatch.setattr(api_router,"_checkout_media_cache",{})
    path=f"/api/checkout/{shop.initial}"
    info=want(await qa.api.get(path))
    assert info["price"]==590 and info["is_subscription"] and info["has_media"]
    rendered=await qa.api.get(path+"/media")
    assert rendered.status_code==200 and rendered.headers["content-type"]=="image/jpeg" and rendered.content==media
    assert (await qa.api.get(path+"/media")).content==media
    fake_photo.download_file.assert_awaited_once()
    want(await qa.api.post(path+"/pay",json={"email":"not email"}),422)
    url="https://example.test/confirm-once"
    record={"id":"created-offline","status":"pending","paid":False,
            "amount":{"value":"590.00","currency":"RUB"},
            "confirmation":{"confirmation_url":url}, "metadata":{
                "bot_id":str(shop.id),"telegram_id":str(BUYER),"client_payment_id":str(shop.initial),
            }}
    create=AsyncMock(return_value=httpx.Response(200,json=record))
    monkeypatch.setattr(payment_link,"_safe_http_request",create)
    shop.provider["created-offline"]=record
    first=want(await qa.api.post(path+"/pay",json={"email":" Buyer@Test.Example "}))
    repeat=want(await qa.api.post(path+"/pay",json={"email":"buyer@test.example"}))
    assert first==repeat=={"confirmation_url":url}
    create.assert_awaited_once()
    sent=create.await_args.kwargs
    assert sent["json"]["amount"]=={"value":"590.00","currency":"RUB"}
    assert sent["json"]["receipt"]["customer"]["email"]=="buyer@test.example"
    assert sent["json"]["save_payment_method"] is True
    assert sent["headers"]["Idempotence-Key"]==str(shop.initial)
    async with qa.db() as s:
        assert (await s.get(ClientPayment,shop.initial)).provider_payment_id=="created-offline"