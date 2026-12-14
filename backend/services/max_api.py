"""Small asynchronous client for the MAX Bot API."""

from __future__ import annotations

from typing import Any, Iterable
from urllib.parse import quote

import httpx


MAX_API_BASE_URL = "https://platform-api2.max.ru"


class MaxAPIError(RuntimeError):
    """An HTTP or API-level error returned by MAX."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        failed_user_ids: Iterable[int] = (),
        payload: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.failed_user_ids = tuple(failed_user_ids)
        self.payload = payload or {}


class MaxAPI:
    """Async MAX client. Pass an ``httpx.AsyncClient`` to reuse/mock transport."""

    def __init__(
        self,
        token: str,
        *,
        base_url: str = MAX_API_BASE_URL,
        timeout: float = 10.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not token or not token.strip():
            raise ValueError("MAX API token is required")
        self._token = token.strip()
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._client = client

    async def get_me(self) -> dict[str, Any]:
        """Return bot identity from GET /me."""
        return await self._request("GET", "/me")

    async def is_member(self, chat_id: int, user_id: int) -> bool:
        """Check membership using GET /chats/{id}/members?user_ids={id}."""
        payload = await self._request(
            "GET",
            f"/chats/{int(chat_id)}/members",
            params={"user_ids": [int(user_id)]},
        )
        members = payload.get("members", [])
        if not isinstance(members, list):
            raise MaxAPIError("MAX returned an invalid members list", payload=payload)
        return any(
            isinstance(member, dict) and member.get("user_id") == int(user_id)
            for member in members
        )

    async def add_member(self, chat_id: int, user_id: int) -> dict[str, Any]:
        """Add one member; raises with failed IDs if MAX reports partial failure."""
        return await self.add_members(chat_id, [user_id])

    async def add_members(
        self, chat_id: int, user_ids: Iterable[int]
    ) -> dict[str, Any]:
        ids = [int(user_id) for user_id in user_ids]
        if not ids:
            raise ValueError("At least one MAX user ID is required")
        if len(ids) > 100:
            raise ValueError("MAX accepts at most 100 user IDs per request")
        payload = await self._request(
            "POST",
            f"/chats/{int(chat_id)}/members",
            json={"user_ids": ids},
        )
        failed_ids = payload.get("failed_user_ids") or []
        if failed_ids:
            raise MaxAPIError(
                payload.get("message") or "MAX could not add all requested users",
                code=payload.get("code"),
                failed_user_ids=failed_ids,
                payload=payload,
            )
        return payload

    async def remove_member(
        self, chat_id: int, user_id: int, *, block: bool = False
    ) -> dict[str, Any]:
        """Remove a member from a chat, optionally blocking them."""
        return await self._request(
            "DELETE",
            f"/chats/{int(chat_id)}/members",
            params={"user_id": int(user_id), "block": str(bool(block)).lower()},
        )

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        headers = {"Authorization": self._token}
        if self._client is not None:
            response = await self._client.request(
                method,
                f"{self._base_url}{quote(path, safe='/{}')}",
                headers=headers,
                timeout=self._timeout,
                **kwargs,
            )
        else:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.request(
                    method,
                    f"{self._base_url}{quote(path, safe='/{}')}",
                    headers=headers,
                    **kwargs,
                )
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        if response.is_error:
            raise MaxAPIError(
                payload.get("message") or f"MAX API returned HTTP {response.status_code}",
                status_code=response.status_code,
                code=payload.get("code"),
                failed_user_ids=payload.get("failed_user_ids") or (),
                payload=payload,
            )
        # MAX uses HTTP 200 for API-level failures on several methods.
        if payload.get("success") is False:
            raise MaxAPIError(
                payload.get("message") or "MAX API operation failed",
                status_code=response.status_code,
                code=payload.get("code"),
                failed_user_ids=payload.get("failed_user_ids") or (),
                payload=payload,
            )
        return payload
