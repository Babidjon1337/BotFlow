"""Small asynchronous client for the MAX Bot API."""

from __future__ import annotations

import asyncio
import os
import ssl
from typing import Any, Iterable, Literal
from urllib.parse import quote, urlsplit

import httpx

from services import max_media_upload


MAX_API_BASE_URL = "https://platform-api2.max.ru"
_MAX_CA_ENV = "MAX_CA_CERT_FILE"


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


class MaxTLSConfigError(MaxAPIError):
    """The operator-provided additional trust for MAX could not be loaded."""


def _max_verify(url: str) -> ssl.SSLContext | Literal[True]:
    # Keep HTTPX's ordinary public/default trust unless the operator opts in.
    # Never extend trust to upload URLs or a caller-provided different origin.
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "platform-api2.max.ru":
        return True
    cafile = os.getenv(_MAX_CA_ENV, "").strip()
    if not cafile:
        return True
    try:
        context = httpx.create_ssl_context(verify=True, trust_env=True)
        context.load_verify_locations(cafile=cafile)
    except (OSError, ValueError):
        raise MaxTLSConfigError("Additional MAX trust could not be loaded") from None
    return context


class MaxAPI:
    """Async MAX client. Pass an ``httpx.AsyncClient`` to reuse/mock transport."""

    def __init__(
        self,
        token: str,
        *,
        base_url: str = MAX_API_BASE_URL,
        timeout: float = 10.0,
        client: httpx.AsyncClient | None = None,
        upload_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not token or not token.strip():
            raise ValueError("MAX API token is required")
        self._token = token.strip()
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._client = client
        self._upload_transport = upload_transport

    async def get_me(self) -> dict[str, Any]:
        """Return bot identity from GET /me."""
        return await self._request("GET", "/me")

    async def set_webhook(
        self, url: str, secret: str, update_types: list[str]
    ) -> None:
        payload = await self._request(
            "POST",
            "/subscriptions",
            json={"url": url, "secret": secret, "update_types": update_types},
        )
        if payload.get("success") is not True:
            raise MaxAPIError("MAX did not confirm the webhook subscription")

    async def delete_webhook(self, url: str) -> None:
        payload = await self._request("DELETE", "/subscriptions", params={"url": url})
        if payload.get("success") is not True:
            raise MaxAPIError("MAX did not confirm the webhook removal")

    async def upload_image(self, data: bytes, filename: str, content_type: str) -> str:
        """Upload an image to MAX, returning its reusable attachment token."""
        upload = await self._request("POST", "/uploads", params={"type": "image"})
        url = upload.get("url")
        parsed = urlsplit(url) if isinstance(url, str) else None
        if not parsed or parsed.scheme != "https" or parsed.netloc != "iu.oneme.ru":
            raise MaxAPIError("MAX returned an unrecognized image upload address")
        kwargs = dict(
            files={"data": (filename, data, content_type)},
            headers={"Authorization": self._token},
            timeout=30.0,
            follow_redirects=False,
        )
        try:
            if self._client is not None:
                response = await self._client.post(url, **kwargs)
            else:
                async with httpx.AsyncClient() as client:
                    response = await client.post(url, **kwargs)
            photos = response.json().get("photos", {})
            tokens = [photo.get("token") for photo in photos.values() if isinstance(photo, dict)]
        except (ValueError, AttributeError, httpx.HTTPError):
            raise MaxAPIError("MAX image upload failed") from None
        if not response.is_success or len(tokens) != 1 or not isinstance(tokens[0], str) or not tokens[0]:
            raise MaxAPIError("MAX did not return an image token", status_code=response.status_code)
        return tokens[0]

    async def upload_media(self, kind: str, data: bytes, filename: str, content_type: str) -> str:
        """Get a reusable token, without sending to a chat or keeping original bytes."""
        if self._base_url != MAX_API_BASE_URL:
            raise MaxAPIError("Native media requires the official MAX API")
        mime = await asyncio.to_thread(max_media_upload.validate_media, kind, data, filename, content_type)
        try:
            ticket = await self._request("POST", "/uploads", params={"type": kind})
            return await max_media_upload.complete_upload(
                kind, ticket, data, filename, mime, transport=self._upload_transport
            )
        except (ValueError, RecursionError, MaxAPIError, httpx.HTTPError):
            # Providers may echo credentials, filename, or signed query in errors.
            raise MaxAPIError("MAX did not confirm the media upload") from None

    async def send_message(
        self,
        user_id: int,
        text: str,
        buttons: list[list[dict[str, Any]]] | None = None,
        *,
        format: str | None = None,
        image_tokens: list[str] | None = None,
        media_tokens: list[tuple[str, str]] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {} if not text and (image_tokens or media_tokens) else {"text": text}
        if format is not None:
            body["format"] = format
        attachments = [
            {"type": "image", "payload": {"token": token}} for token in (image_tokens or [])
        ]
        if media_tokens:
            if self._base_url != MAX_API_BASE_URL:
                raise MaxAPIError("Native media requires the official MAX API")
            attachments = max_media_upload.attachments_for(
                [*(("image", token) for token in (image_tokens or [])), *media_tokens], bool(buttons)
            )
        if buttons:
            attachments.append({"type": "inline_keyboard", "payload": {"buttons": buttons}})
        if attachments:
            body["attachments"] = attachments
        try:
            return await self._request("POST", "/messages", params={"user_id": int(user_id)}, json=body)
        except MaxAPIError as exc:
            if not media_tokens:
                raise
            raise MaxAPIError("MAX rejected the media message", status_code=exc.status_code,
                              code=exc.code if exc.code == "attachment.not.ready" else None) from None
        except httpx.HTTPError:
            if not media_tokens:
                raise
            raise MaxAPIError("MAX media delivery could not be confirmed") from None

    async def answer_callback(self, callback_id: str) -> dict[str, Any]:
        return await self._request(
            "POST", "/answers", params={"callback_id": callback_id}, json={}
        )

    async def get_chat(self, chat_id: int) -> dict[str, Any]:
        return await self._request("GET", f"/chats/{int(chat_id)}")

    async def get_membership(self, chat_id: int) -> dict[str, Any]:
        membership = await self._request("GET", f"/chats/{int(chat_id)}/members/me")
        if type(membership.get("user_id")) is not int or type(membership.get("is_admin")) is not bool:
            raise MaxAPIError("MAX returned invalid bot membership")
        return membership

    async def is_member(self, chat_id: int, user_id: int) -> bool:
        """Check membership using GET /chats/{id}/members?user_ids={id}."""
        payload = await self._request(
            "GET",
            f"/chats/{int(chat_id)}/members",
            params={"user_ids": [int(user_id)]},
        )
        members = payload.get("members")
        if not isinstance(members, list) or any(
            not isinstance(member, dict) or type(member.get("user_id")) is not int
            for member in members
        ):
            raise MaxAPIError("MAX returned an invalid members list", payload=payload)
        return any(member["user_id"] == int(user_id) for member in members)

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
        url = f"{self._base_url}{quote(path, safe='/{}')}"
        if self._client is not None:
            response = await self._client.request(
                method,
                url,
                headers=headers,
                timeout=self._timeout,
                follow_redirects=False,
                **kwargs,
            )
        else:
            async with httpx.AsyncClient(
                timeout=self._timeout, verify=_max_verify(url)
            ) as client:
                response = await client.request(
                    method,
                    url,
                    headers=headers,
                    follow_redirects=False,
                    **kwargs,
                )
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        if not response.is_success:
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
