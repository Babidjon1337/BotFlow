from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from aiogram.methods import DeleteWebhook, GetMe, SetWebhook
from aiogram.types import User as TgUser

from conftest import headers, signed
import main
import max_router
from database.models import BotConfig, Lead, User

pytestmark = pytest.mark.anyio
OWNER, OTHER, ADMIN, DISABLED = 99101, 99102, 99103, 99104


def want(result, status=200):
    assert result.status_code == status, (result.request.method, result.request.url.path, result.text[:900])
    return result.json()


async def draft(qa, platform="telegram", user=OWNER, name=None):
    return want(await qa.api.post("/api/bots", headers=headers(user),
                                  json={"displayName": name or f"Audit {platform}", "platform": platform}))


async def test_real_signed_login_role_and_disabled_account(qa):
    want(await qa.api.get("/"))
    api = qa.api
    assert api
    want(await api.get("/api/bots"), 401)
    want(await api.post("/api/auth", headers={"X-Telegram-Id": str(ADMIN)}, json={}), 401)
    got = want(await api.post("/api/auth", json={"initData": signed(OWNER)}))
    assert got["user"]["telegram_id"] == OWNER and not got["user"]["is_admin"]
    assert got["bots"] == []
    want(await api.post("/api/auth", json={"initData": signed(OWNER, age=172800)}), 401)
    want(await api.get("/api/admin/overview", headers=headers(OWNER)), 403)
    assert want(await api.post("/api/auth", json={"initData": signed(ADMIN)}))["user"]["is_admin"]
    want(await api.get("/api/admin/users", headers=headers(ADMIN)))
    async with qa.db.begin() as s:
        s.add(User(telegram_id=DISABLED, is_disabled=True))
    want(await api.post("/api/auth", json={"initData": signed(DISABLED)}), 403)
    want(await api.get("/api/bots", headers=headers(DISABLED)), 403)


async def test_bot_config_saves_funnel_refuses_cross_platform_and_foreign_owner(qa):
    a = await draft(qa)
    bid = a["id"]
    h = headers(OWNER)
    url = f"/api/bots/{bid}"
    want(await qa.api.get(url, headers=headers(OTHER)), 404)
    want(await qa.api.put(url, headers=headers(OTHER), json={"displayName": " чужой "}), 404)
    want(await qa.api.put(url, headers=h, json={"platform": "max"}), 409)
    changed = want(await qa.api.patch(url, headers=h, json={"displayName": "Audit 2"}))
    assert changed["id"] == bid and changed["displayName"] == "Audit 2"
    assert want(await qa.api.get(url+"/quote", headers=h))["platforms"] == ["telegram"]
    assert not want(await qa.api.get(url+"/readiness", headers=h))["isReady"]
    schema = {"version": 2, "nodes": [], "funnelComplete": True}
    saved = want(await qa.api.put(url+"/funnel", headers=h, json=schema))
    assert not saved["funnelComplete"]
    assert want(await qa.api.get(url+"/funnel", headers=h))["nodes"] == []
    data = want(await qa.api.get("/api/bots", headers=h))["bots"]
    assert [x["id"] for x in data] == [bid]
    want(await qa.api.delete(url, headers=h))
    want(await qa.api.get(url, headers=h), 404)


async def test_telegram_token_fake_transport_failure_then_retry(qa, monkeypatch):
    draft_bot = await draft(qa)
    b = f"/api/bots/{draft_bot['id']}"
    h = headers(OWNER)
    seen = []
    fail = True

    async def session(bot, method, **_kw):
        seen.append((bot.id, method))
        if isinstance(method, GetMe):
            return TgUser(id=7654321, is_bot=True, first_name="Sample", username="fake_sample_bot")
        if isinstance(method, SetWebhook):
            if fail:
                raise RuntimeError("offline simulated outage")
            return True
        if isinstance(method, DeleteWebhook):
            return True
        raise AssertionError(type(method))

    monkeypatch.setattr(main.app.state, "session", session, raising=False)
    fake_token = "7654321:test_fixture_never_valid"
    failed = await qa.api.patch(b, headers=h, json={"token": fake_token})
    want(failed, 502)
    async with qa.db() as s:
        row = await s.get(BotConfig, draft_bot["id"])
        assert row.tg_bot_id is None and row.bot_token_enc is None
    fail = False
    connected = want(await qa.api.patch(b, headers=h, json={"token": fake_token}))
    assert fake_token not in str(connected)
    assert connected["username"] == "fake_sample_bot"
    webhook = seen[-1][1]
    assert isinstance(webhook, SetWebhook) and webhook.url.endswith(f"/webhook/bots/{draft_bot['id']}")
    want(await qa.api.post(f"/webhook/bots/{draft_bot['id']}", json={}), 403)


async def test_max_connection_webhook_isolation_and_chat_registration(qa, monkeypatch):
    m = await draft(qa, "max")
    t = await draft(qa)
    memo = {}
    class Transport:
        def __init__(self, _token):
            pass
        async def get_me(self):
            return {"user_id": 456789, "is_bot": True, "username": "fake_max"}
        async def set_webhook(self, url, secret, updates):
            memo.update(url=url, secret=secret, updates=updates)
        async def get_chat(self, chat_id):
            return {"title": "Synthetic group", "type": "chat"}

    monkeypatch.setattr(max_router, "MaxAPI", Transport)
    h = headers(OWNER)
    url = f"/api/bots/{m['id']}/max"
    want(await qa.api.post(f"/api/bots/{t['id']}/max", headers=h, json={"token": "fake"}), 409)
    want(await qa.api.post(url, headers=headers(OTHER), json={"token": "fake"}), 404)
    want(await qa.api.post(url, headers=h, json={"token": "not v"}), 400)
    assert not want(await qa.api.get(url,headers=h))["connected"]
    assert want(await qa.api.post(url, headers=h, json={"token": "fake"})) == {
        "connected": True, "botId": m["id"], "maxBotId": "456789", "username": "fake_max", "botUrl": "https://max.ru/fake_max",
    }
    assert memo["url"].endswith(f"/webhook/max/{m['id']}")
    w = f"/webhook/max/{m['id']}"
    update = {"update_type": "bot_added", "chat_id": 420001}
    want(await qa.api.post(w,json=update), 403)
    want(await qa.api.post(w,json=[],headers={"X-Max-Bot-Api-Secret": memo["secret"]}), 400)
    for _ in range(2):
        want(await qa.api.post(w,json=update,headers={"X-Max-Bot-Api-Secret": memo["secret"]}))
    listed = want(await qa.api.get(f"/api/bots/{m['id']}/connected-chats",headers=h))
    assert str(listed).count("Synthetic group") == 1
    want(await qa.api.post(w,json={**update,"update_type": "bot_removed"},
                          headers={"X-Max-Bot-Api-Secret": memo["secret"]}))
    after = want(await qa.api.get(f"/api/bots/{m['id']}/connected-chats",headers=h))
    assert "Synthetic group" not in str(after)


async def test_tariff_crud_foreign_owner_and_invoice_format(qa):
    b = await draft(qa)
    h = headers(OWNER)
    url = f"/api/bots/{b['id']}/tariffs"
    payload = {"name":"Fixture access", "price":590, "paymentType":"recurring",
               "recurringPeriod":"1_day", "deliverables":[]}
    made = want(await qa.api.post(url, headers=h, json=payload))
    tariff = url + "/" + made["id"]
    assert want(await qa.api.get(tariff, headers=h))["name"] == payload["name"]
    want(await qa.api.delete(tariff, headers=headers(OTHER)), 404)
    assert want(await qa.api.put(tariff, headers=h, json={"name":"Renamed"}))["name"] == "Renamed"
    want(await qa.api.get(url, headers=h))
    want(await qa.api.get(url+"/stats", headers=h))
    want(await qa.api.delete(tariff, headers=h))
    # It is deactivated, not hard-deleted, to preserve already paid subscriptions.
    assert want(await qa.api.get(tariff, headers=h))["isActive"] is False
    want(await qa.api.get("/api/checkout/"+str(uuid4())),404)


async def test_audience_scheduled_broadcast_admin_separation(qa):
    b = await draft(qa)
    h = headers(OWNER)
    p = f"/api/bots/{b['id']}"
    async with qa.db.begin() as s:
        s.add_all([
            Lead(bot_id=b["id"], telegram_id=80801, first_name="Included", agreed_to_tos=True),
            Lead(bot_id=b["id"], telegram_id=80802, first_name="Archived", agreed_to_tos=True, is_archived=True),
        ])
    leads = want(await qa.api.get(p+"/audience",headers=h))
    assert "Included" in str(leads) and "Archived" not in str(leads)
    want(await qa.api.get(p+"/stats",headers=h))
    want(await qa.api.get(p+"/leads", headers=headers(OTHER)),404)
    future = (datetime.now(timezone.utc)+timedelta(days=2)).isoformat()
    broadcast = want(await qa.api.post(p+"/broadcasts",headers=h,json={
        "text":"Offline campaign", "audience":"all", "scheduledAt":future,
    }))
    key="/api/broadcasts/"+broadcast["id"]
    assert broadcast["status"]=="scheduled" and broadcast["totalRecipients"]==1
    want(await qa.api.get(p+"/broadcasts",headers=h))
    want(await qa.api.get(key,headers=headers(OTHER)),404)
    want(await qa.api.post(key+"/cancel",headers=headers(OTHER)),404)
    assert want(await qa.api.post(key+"/cancel",headers=h))["status"]=="cancelled"
    want(await qa.api.post(key+"/retry",headers=h),400)
    want(await qa.api.get("/api/admin/payments", headers=h),403)
    want(await qa.api.get("/api/admin/payments", headers=headers(ADMIN)))



async def test_profile_privacy_and_disabled_saas_billing_contract(qa,monkeypatch):
    from unittest.mock import AsyncMock
    import api_router
    charge=AsyncMock()
    monkeypatch.setattr(api_router,"create_checkout",charge)
    a=await draft(qa,"max")
    h=headers(OWNER)
    r=want(await qa.api.put("/api/profile/notification-settings",headers=h,json={
        "email":" QA@Example.Test ","emailBillingNotificationsEnabled":False,
    }))
    assert r["email"]=="qa@example.test" and not r["email_billing_notifications_enabled"]
    want(await qa.api.put("/api/profile/notification-settings",headers=h,json={"email":"not email"}),422)
    assert want(await qa.api.get("/api/billing/catalog",headers=h))["products"][0]["price"]>0
    status=want(await qa.api.get("/api/billing/status",headers=h))
    assert not status["billing_enabled"] and status["payments"]==[]
    payload={"botId":a["id"],"email":"qa@example.test","product":"pro","confirmedAmountRub":990}
    want(await qa.api.post("/api/billing/checkout",headers=h,json=payload),422)
    want(await qa.api.post("/api/billing/checkout",headers=h,json={**payload,"offerAccepted":True}),403)
    charge.assert_not_awaited()



async def test_admin_suspension_visible_in_audit_and_reversible(qa):
    from sqlalchemy import select
    await draft(qa,"telegram",OTHER)
    async with qa.db() as s:
        row=await s.scalar(select(User).where(User.telegram_id==OTHER))
        uid=row.id
    action=f"/api/admin/users/{uid}/access"
    want(await qa.api.post(action,headers=headers(OWNER),json={"disabled":True}),403)
    want(await qa.api.post(action,headers=headers(ADMIN),json={"disabled":True,"stopActiveBots":False}))
    want(await qa.api.get("/api/bots",headers=headers(OTHER)),403)
    audit=want(await qa.api.get("/api/admin/audit-log",headers=headers(ADMIN)))
    assert audit["entries"] and str(uid) in str(audit["entries"][0])
    want(await qa.api.get(f"/api/admin/users/{uid}",headers=headers(ADMIN)))
    want(await qa.api.post(action,headers=headers(ADMIN),json={"disabled":False}))
    assert want(await qa.api.get("/api/bots",headers=headers(OTHER)))["bots"]
