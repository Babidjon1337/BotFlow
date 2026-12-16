"""Standalone contract tests for the MAX API client."""

import asyncio
import json

import httpx
import pytest

from services.max_api import MaxAPI, MaxAPIError


def test_get_me_uses_authorization_header():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/me"
        assert request.headers["Authorization"] == "secret-token"
        return httpx.Response(200, json={"user_id": 9, "is_bot": True})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await MaxAPI("secret-token", client=client).get_me()

    result = asyncio.run(run())

    assert result["user_id"] == 9


def test_membership_filters_by_user_id():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/chats/12/members"
        assert request.url.params.get("user_ids") == "44"
        return httpx.Response(
            200,
            json={"members": [{"user_id": 44}, {"user_id": 55}]},
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await MaxAPI("token", client=client).is_member(12, 44)

    result = asyncio.run(run())

    assert result is True


def test_http_200_success_false_is_an_error():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"success": False, "code": "not.found", "message": "Missing"},
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(MaxAPIError, match="Missing") as exc_info:
                await MaxAPI("token", client=client).remove_member(12, 44)
            return exc_info.value

    error = asyncio.run(run())

    assert error.status_code == 200
    assert error.code == "not.found"


def test_add_member_surfaces_failed_user_ids_even_on_success_response():
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.read() == b'{"user_ids":[44]}'
        return httpx.Response(
            200,
            json={"success": True, "failed_user_ids": [44]},
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(MaxAPIError) as exc_info:
                await MaxAPI("token", client=client).add_member(12, 44)
            return exc_info.value

    error = asyncio.run(run())

    assert error.failed_user_ids == (44,)


def test_remove_member_passes_user_id_and_block_flag():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "DELETE"
        assert request.url.params["user_id"] == "44"
        assert request.url.params["block"] == "true"
        return httpx.Response(200, json={"success": True})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await MaxAPI("token", client=client).remove_member(
                12, 44, block=True
            )

    result = asyncio.run(run())

    assert result["success"] is True


def test_image_uploaded_once_then_reused_with_keyboard():
    calls = []

    async def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/uploads":
            assert request.url.params["type"] == "image"
            return httpx.Response(200, json={"url": "https://iu.oneme.ru/uploadImage?r=test"})
        if request.url.path == "/uploadImage":
            assert request.headers["Authorization"] == "bot-token"
            assert b'name="data"; filename="photo.jpg"' in request.content
            return httpx.Response(200, json={"photos": {"42": {"token": "image-token"}}})
        assert request.url.params["user_id"] in {"1", "2"}
        attachments = json.loads(request.content)["attachments"]
        assert attachments[0] == {"type": "image", "payload": {"token": "image-token"}}
        assert attachments[1]["type"] == "inline_keyboard"
        return httpx.Response(200, json={"message": {"body": {}}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            api = MaxAPI("bot-token", client=client)
            token = await api.upload_image(b"image-data", "photo.jpg", "image/jpeg")
            for user in (1, 2):
                await api.send_message(user, "Hello", [[{"type": "callback", "text": "OK", "payload": "ok"}]], image_tokens=[token])

    asyncio.run(run())
    assert calls == ["/uploads", "/uploadImage", "/messages", "/messages"]


def test_image_upload_does_not_send_token_to_unknown_host():
    async def handler(request):
        assert request.url.host == "platform-api2.max.ru"
        return httpx.Response(200, json={"url": "https://unknown.example/upload"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(MaxAPIError, match="unrecognized"):
                await MaxAPI("bot-token", client=client).upload_image(b"x", "x.jpg", "image/jpeg")

    asyncio.run(run())
