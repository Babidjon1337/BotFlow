"""Fresh, offline upload → reusable token → send contract; no real media or account."""
import asyncio
import json
import logging
import socket

import httpx
import pytest

from services.max_api import MaxAPI, MaxAPIError
from services.max_media_upload import MAX_MEDIA_BYTES, classify_media, validate_media


FAKE_BOT = "fixture-bot-credential"
FAKE_ATTACHMENT = "offline-only-reusable"
CANARY = "fixture-private-signed-query"
MP4 = bytes.fromhex("000000186674797069736f6d0000000069736f6d6d703432")
MP3 = bytes.fromhex("fffb9000") + bytes(413)  # 128 kbps, 44.1 kHz layer III frame
PDF = b"%PDF-1.6\nfixture\n%%EOF\n"
AUDIO = "https://omu.okcdn.ru/upload.do?"
VIDEO = "https://omub.okcdn.ru/upload.do?"
FILE = "https://fu.oneme.ru/api/upload.do?"
FORMAT = [
    ("audio", "sound.mp3", "audio/mp3", "audio/mpeg", MP3, AUDIO),
    ("video", "clip.mp4", "video/mp4", "video/mp4", MP4, VIDEO),
    ("file", "memo.pdf", "application/pdf", "application/pdf", PDF, FILE),
    ("file", "текст.txt", "application/octet-stream", "text/plain", "привет".encode(), FILE),
]


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("No network allowed; all provider calls must use MockTransport")
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)


@pytest.mark.parametrize("kind,name,mime,canonical,raw,cdn", FORMAT)
def test_upload_once_reuse_twice_no_inbox_or_disks(kind, name, mime, canonical, raw, cdn, caplog):
    actions = []
    caplog.set_level(logging.DEBUG)

    def api_request(req):
        assert req.url.host == "platform-api2.max.ru"
        assert req.headers["authorization"] == FAKE_BOT
        assert req.method == "POST"
        actions.append(req.url.path)
        if req.url.path == "/uploads":
            assert req.url.params["type"] == kind
            ticket = {"url": cdn + "sig=" + CANARY}
            if kind != "file":
                ticket["token"] = FAKE_ATTACHMENT
            return httpx.Response(200, json=ticket)
        assert req.url.path == "/messages"
        assert req.url.params["user_id"] in {"41", "42"}
        assert json.loads(req.content) == {"attachments": [{"type": kind, "payload": {"token": FAKE_ATTACHMENT}}]}
        return httpx.Response(200, json={"message": {"ok": True}})

    def cdn_request(req):
        actions.append("cdn")
        assert req.url == cdn + "sig=" + CANARY and req.method == "POST"
        assert not any(h in req.headers for h in ("authorization", "cookie", "proxy-authorization", "x-api-key"))
        assert b'name="data"; filename="' in req.content and raw in req.content
        assert f"Content-Type: {canonical}".encode() in req.content
        if kind == "file":
            return httpx.Response(200, json={"fileId": 7842, "token": FAKE_ATTACHMENT})
        return httpx.Response(200, content=b"<retval>1</retval>")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(api_request),
                                     headers={"X-Api-Key": "never-forward"}, cookies={"private": "cookie"}) as api:
            bot = MaxAPI(FAKE_BOT, client=api, upload_transport=httpx.MockTransport(cdn_request))
            attached = await bot.upload_media(kind, raw, name, mime)
            assert attached == FAKE_ATTACHMENT and actions == ["/uploads", "cdn"]
            for to in (41, 42):
                await bot.send_message(to, "", media_tokens=[(kind, attached)])
        assert actions == ["/uploads", "cdn", "/messages", "/messages"]
    asyncio.run(run())
    assert all(v not in caplog.text for v in (FAKE_BOT, FAKE_ATTACHMENT, CANARY))


@pytest.mark.parametrize("url", [
    "https://other.invalid/upload.do?ticket=test", AUDIO + "x=1",
    "http://omub.okcdn.ru/upload.do?ticket=test",
    "https://omub.okcdn.ru:9443/upload.do?ticket=test",
    "https://user@omub.okcdn.ru/upload.do?ticket=test",
    "https://omub.okcdn.ru/other?ticket=test", VIDEO + "x=1#fragment",
    VIDEO, None, {},
])
def test_bad_destination_never_receives_bytes(url):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req:
                httpx.Response(200, json={"url": url, "token": FAKE_ATTACHMENT}))) as api:
            bot = MaxAPI(FAKE_BOT, client=api, upload_transport=httpx.MockTransport(
                lambda req: pytest.fail("bytes sent to unapproved destination")))
            with pytest.raises(MaxAPIError, match="did not confirm"):
                await bot.upload_media("video", MP4, "clip.mp4", "video/mp4")
    asyncio.run(run())


@pytest.mark.parametrize("kind,status,reply", [
    ("video", 200, b"<retval>0</retval>"), ("audio", 204, b""),
    ("video", 200, b"invalid" * 3000), ("audio", 200, b'{"ok":true}'),
    ("file", 200, b'{"token":"x"}'), ("file", 200, b'{"fileId":false, "token":"x"}'),
    ("file", 200, b'{"fileId":444}'), ("file", 200, b'{"fileId":444, "token":" "}'),
    ("file", 200, b"not-json"), ("file", 500, CANARY.encode()),
    ("video", 307, b""), ("audio", 301, b""),
])
def test_failure_never_commits_token_or_follows_redirect(kind, status, reply):
    data = {"video": (MP4, "v.mp4", VIDEO), "audio": (MP3, "a.mp3", AUDIO), "file": (PDF, "f.pdf", FILE)}
    raw, name, url = data[kind]
    calls = []
    def cdn(req):
        calls.append(req.url.host)
        return httpx.Response(status, content=reply, headers={"Location": "https://other.invalid/upload"})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={
            "url": url + "sig=" + CANARY, "token": FAKE_ATTACHMENT})), follow_redirects=True) as api:
            bot = MaxAPI(FAKE_BOT, client=api, upload_transport=httpx.MockTransport(cdn))
            with pytest.raises(MaxAPIError) as err:
                await bot.upload_media(kind, raw, name, "")
            assert not err.value.payload and all(v not in str(err.value) for v in (FAKE_ATTACHMENT, CANARY))
    asyncio.run(run())
    assert len(calls) == 1


@pytest.mark.parametrize("kind,raw,name,mime", [
    ("video", b"no container", "v.mp4", "video/mp4"), ("video", MP4, "v.mp4", "audio/mpeg"),
    ("audio", b"ID3", "x.mp3", "audio/mpeg"), ("audio", MP3[:-1], "x.mp3", ""),
    ("file", MP4, "clip.mp4", "video/mp4"), ("file", b"\0", "x.txt", ""),
    ("file", b"a", "../x.txt", "text/plain"), ("file", PDF, "x" * 200 + ".pdf", ""),
    ("file", b"", "x.txt", ""), ("file", b"abc", "x.pdf", ""),
    ("file", b"a", "x.exe", ""), ("file", b"pdf" * ((MAX_MEDIA_BYTES // 3) + 1), "x.pdf", ""),
], ids=["fake-mp4","mime-mismatch","id3-only","truncated-audio","wrong-kind","binary-text",
        "path","name-limit","empty","fake-pdf","unknown","too-large"])
def test_invalid_input_rejected_before_ticket(kind, raw, name, mime):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: pytest.fail("unexpected ticket"))) as api:
            with pytest.raises(ValueError):
                await MaxAPI(FAKE_BOT, client=api).upload_media(kind, raw, name, mime)
    asyncio.run(run())


def test_sixty_minute_audio_limit_and_vbr():
    frame = bytes.fromhex("ffe31800") + bytes(68)  # MPEG 2.5, 8000 Hz, 576 samples/frame, 8 kbps
    assert validate_media("audio", frame * 50000, "a.mp3", "") == "audio/mpeg"
    with pytest.raises(ValueError):
        validate_media("audio", frame * 50001, "a.mp3", "")
    frame_64 = bytes.fromhex("fffb5000") + bytes(204)
    assert validate_media("audio", MP3 + frame_64, "a.mp3", "") == "audio/mpeg"
    assert classify_media("A.PDF", "application/octet-stream") == ("file", "application/pdf")


@pytest.mark.parametrize("media,keyboard", [
    ([("file", "a"), ("image", "b")], False), ([("file", "a"), ("file", "b")], False),
    ([("audio", "a")], True), ([("audio", "a"), ("video", "b")], False),
    ([("image", "a")] * 12, True), ([("other", "a")], False), ([("video", "")], False)
])
def test_invalid_combinations_make_no_provider_request(media, keyboard):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: pytest.fail("unexpected send"))) as api:
            with pytest.raises(ValueError):
                await MaxAPI(FAKE_BOT, client=api).send_message(1, "", buttons=[[{}]] if keyboard else None,
                                                               media_tokens=media)
    asyncio.run(run())


def test_document_and_keyboard_mixed_album_order_error_redaction_and_safe_origin():
    calls = []
    def api_request(req):
        body = json.loads(req.content)
        calls.append(body["attachments"])
        return httpx.Response(400, json={"code": "attachment.not.ready", "message": CANARY})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(api_request)) as api:
            bot = MaxAPI(FAKE_BOT, client=api)
            for media in ([("file", "a")], [("image", "a"), ("video", "b")]):
                with pytest.raises(MaxAPIError) as err:
                    await bot.send_message(7, "", buttons=[[{}]], media_tokens=media)
                assert err.value.code == "attachment.not.ready" and err.value.status_code == 400
                assert not err.value.payload and CANARY not in str(err.value)
            wrong = MaxAPI(FAKE_BOT, client=api, base_url="https://other.invalid")
            with pytest.raises(MaxAPIError):
                await wrong.upload_media("audio", MP3, "a.mp3", "audio/mpeg")
            with pytest.raises(MaxAPIError):
                await wrong.send_message(5, "", media_tokens=[("file", "a")])
    asyncio.run(run())
    assert [[a["type"] for a in call] for call in calls] == [
        ["file", "inline_keyboard"], ["image", "video", "inline_keyboard"]]


def test_ticket_error_or_missing_audio_token_never_contacts_cdn():
    async def run():
        for status, body in [(200, {"url": AUDIO + "sig=test"}), (403, {"message": CANARY})]:
            async with httpx.AsyncClient(transport=httpx.MockTransport(
                lambda req: httpx.Response(status, json=body))) as api:
                bot = MaxAPI(FAKE_BOT, client=api, upload_transport=httpx.MockTransport(
                    lambda req: pytest.fail("cdn should not receive any request")))
                with pytest.raises(MaxAPIError) as err:
                    await bot.upload_media("audio", MP3, "a.mp3", "")
                assert CANARY not in str(err.value) and not err.value.payload
    asyncio.run(run())


def test_default_cdn_transport_public_trust_bounded_stream_and_clean_close(monkeypatch):
    constructed = []
    closed = []
    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b" " * 16384
            yield b"x"
            pytest.fail("Oversize CDN response should not continue reading")
        async def aclose(self):
            closed.append("response")

    class FixtureCDN(httpx.AsyncBaseTransport):
        def __init__(self, **kwargs):
            constructed.append(kwargs)
        async def handle_async_request(self, req):
            assert not req.headers.get("authorization") and isinstance(req.stream, httpx.AsyncByteStream)
            return httpx.Response(200, stream=Stream())
        async def aclose(self):
            closed.append("transport")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(
            200, json={"url": VIDEO + "sig=test", "token": FAKE_ATTACHMENT}))) as api:
            monkeypatch.setattr(httpx, "AsyncHTTPTransport", FixtureCDN)
            monkeypatch.setenv("MAX_CA_CERT_FILE", "not-for-the-cdn")
            with pytest.raises(MaxAPIError) as err:
                await MaxAPI(FAKE_BOT, client=api).upload_media("video", MP4, "clip.mp4", "")
            assert not err.value.payload
        assert constructed == [{"verify": True, "trust_env": False, "retries": 0}]
        assert closed == ["response", "transport"]
    asyncio.run(run())
