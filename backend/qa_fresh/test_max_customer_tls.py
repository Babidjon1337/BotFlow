"""Signed customer MAX form separates an invalid token from transport/trust."""

import httpx
import pytest

from conftest import headers
import max_router
from services.max_api import MaxAPI
from test_dashboard_journeys import OWNER, draft

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(("failure", "status", "message"), [
    ("invalid_token", 400, "Токен MAX недействителен"),
    ("connection", 502, "не удалось связаться с MAX"),
    ("missing_ca_file", 503, "не смог загрузить сертификат MAX"),
])
async def test_customer_max_connection_errors_are_distinct(qa, monkeypatch, tmp_path, failure, status, message):
    bot = await draft(qa, "max")
    path = f"/api/bots/{bot['id']}/max"
    secret = "synthetic-do-not-echo"
    attempts = []

    def respond(request):
        attempts.append(request.url.path)
        if failure == "connection":
            raise httpx.ConnectError(secret)
        return httpx.Response(401, json={"message": secret})

    if failure == "missing_ca_file":
        monkeypatch.setenv("MAX_CA_CERT_FILE", str(tmp_path / "missing-test-ca.pem"))
        result = await qa.api.post(path, headers=headers(OWNER), json={"token": secret})
    else:
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as wire:
            monkeypatch.setattr(max_router, "MaxAPI", lambda token: MaxAPI(token, client=wire))
            result = await qa.api.post(path, headers=headers(OWNER), json={"token": secret})

    assert result.status_code == status and secret not in result.text
    assert message.casefold() in result.text.casefold()
    assert attempts == ([] if failure == "missing_ca_file" else ["/me"])
    assert (await qa.api.get(path, headers=headers(OWNER))).json()["connected"] is False
