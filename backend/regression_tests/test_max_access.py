from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from services import max_access


@pytest.mark.anyio
@pytest.mark.parametrize("protected,still_member", [(True, False), (False, True), (False, False)])
async def test_max_revoke_requires_last_grant_and_confirmed_removal(monkeypatch, protected, still_member):
    grant = SimpleNamespace(
        id=1, bot_id=2, lead_id=3, chat_id="-400", status="active",
        expires_at=datetime.now(timezone.utc) - timedelta(hours=5),
    )
    api = AsyncMock()
    api.is_member.side_effect = [True, still_member]
    session = AsyncMock()
    session.get.return_value = grant
    session.scalar.side_effect = [SimpleNamespace(id=3, telegram_id=9), protected]
    ctx = MagicMock()
    ctx.__aenter__.return_value = session
    monkeypatch.setattr(max_access, "async_session", lambda: ctx)
    monkeypatch.setattr(max_access, "max_client", AsyncMock(return_value=api))

    removed, pending = await max_access.revoke_max_grants([grant])
    if protected:
        api.remove_member.assert_not_awaited()
    else:
        api.remove_member.assert_awaited_once_with(-400, 9)
    assert (removed, pending) == (int(not protected and not still_member), int(still_member))
    assert grant.status == ("active" if still_member else "expired")


@pytest.mark.anyio
async def test_max_private_group_only(monkeypatch):
    api = AsyncMock()
    api.get_membership.return_value = {"is_admin": True, "permissions": ["add_remove_members"]}
    monkeypatch.setattr(max_access, "max_client", AsyncMock(return_value=api))
    monkeypatch.setattr(max_access, "list_connected_chats", AsyncMock(return_value=[SimpleNamespace(chat_id="-2")]))
    bot = SimpleNamespace(id=4)
    for kind, public in [("channel", False), ("chat", True)]:
        api.get_chat.return_value = {"type": kind, "is_public": public}
        with pytest.raises(ValueError):
            await max_access.verify_groups(bot, ["-2"])
    api.get_chat.return_value = {"type": "chat", "is_public": False}
    await max_access.verify_groups(bot, ["-2"])
