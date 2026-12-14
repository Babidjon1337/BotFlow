"""Standalone contract tests for the MAX API client."""

import asyncio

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
