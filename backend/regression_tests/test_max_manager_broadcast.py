from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from database.requests import broadcast_rq
from services.broadcast import _max_broadcast_keyboard, _max_broadcast_text
from services.funnel_readiness import evaluate_funnel_readiness
from services.manager_link import build_manager_contact_link


def _application_funnel(url, text=""):
    return {"nodes": [
        {"id": "start", "content": "Привет", "buttonText": "Написать"},
        {"id": "payment", "paymentMode": "application", "managerUrl": url,
         "managerText": text, "tariffs": [{"name": "План", "price": 0}]},
    ]}


def test_max_manager_link_does_not_require_telegram_user_or_draft():
    target = "https://max.ru/u/manager"
    assert build_manager_contact_link(target, "Черновик", platform="max") == target
    assert evaluate_funnel_readiness(
        _application_funnel(target), platform="max",
        has_payment_provider=False, has_payment_credentials=False,
    ).is_ready


@pytest.mark.parametrize("target", ["@manager", "javascript:alert(1)", "https://user@max.ru", "https://max.ru/a b", "https://[broken"])
def test_max_manager_invalid_urls_are_rejected(target):
    assert build_manager_contact_link(target, platform="max") is None


def test_telegram_still_rewrites_contact_to_prefilled_draft():
    assert build_manager_contact_link("@manager", "hi") == "https://t.me/manager?text=hi"
    assert build_manager_contact_link("https://max.ru/u/manager", "hi") is None


def test_max_broadcast_plain_text_preserves_special_characters():
    assert _max_broadcast_text(SimpleNamespace(platform="max", text="A < B **literal** &")) == "A < B **literal** &"
    assert _max_broadcast_text(SimpleNamespace(platform="telegram", text="<b>legacy</b>")) == "legacy"


def test_scheduled_max_broadcast_keeps_only_selected_active_tariffs():
    bot = SimpleNamespace(funnel_schema={"nodes": [{"kind": "payment", "tariffs": [
        {"id": "free", "name": "Free", "price": 0},
        {"id": "inactive", "name": "Closed", "isActive": False},
        {"id": "other", "name": "Not selected"},
    ]}]})
    removed = SimpleNamespace(button={"type": "tariffs", "tariffIds": ["removed", "inactive"]})
    selected = SimpleNamespace(button={"type": "tariffs", "tariffIds": ["removed", "free"]})
    assert _max_broadcast_keyboard(removed, bot) == []
    assert _max_broadcast_keyboard(selected, bot) == [[{
        "type": "callback", "text": "Free — 0 ₽", "payload": "tariff:free",
    }]]


class _FakeSession:
    def __init__(self):
        self.get = AsyncMock(return_value=SimpleNamespace(platform="max"))
        self.scalars = AsyncMock(return_value=SimpleNamespace(
            all=lambda: [SimpleNamespace(id=12, telegram_id=45)],
        ))
        self.flush = AsyncMock()
        self.commit = AsyncMock()
        self.refresh = AsyncMock()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    def add(self, broadcast):
        from uuid import uuid4
        broadcast.id = uuid4()

    def add_all(self, recipients):
        self.recipients = recipients


@pytest.mark.anyio
async def test_max_broadcast_persists_platform_and_rejects_unsupported_media(monkeypatch):
    from uuid import uuid4

    session = _FakeSession()
    monkeypatch.setattr(broadcast_rq, "async_session", lambda: session)
    created = await broadcast_rq.create_broadcast(7, "hello", "paid")
    assert created.platform == "max"
    assert created.total_recipients == 1
    assert len(session.recipients) == 1
    with pytest.raises(ValueError, match="только текст и кнопки"):
        await broadcast_rq.create_broadcast(7, "hello", "all", media_asset_ids=[str(uuid4())])
